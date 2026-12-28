using System.Text.Json;
using Polysharp.Core.Model;

namespace Polysharp.Core.Actions;

/// <summary>
/// Base of the replay-facing action hierarchy. The engine's own design rule
/// (validated in docs/engine/differential-fuzzing.md) is followed strictly: outcome-bearing
/// fields (Damage, Reward, Cost, Score, Type…) are resolved before the action
/// executes and are trusted here verbatim — nothing is recomputed.
/// </summary>
public abstract class GameAction
{
    public GameAction Copy()
    {
        var copy=(GameAction)MemberwiseClone();
        if(copy is MoveAction move) move.Path=new(move.Path);
        if(copy is Forward.ScoutMoveForwardAction scout) scout.Path=new(scout.Path);
        if(copy is UpdateCityConnectionsAction connections) connections.PlayersToUpdate=new(connections.PlayersToUpdate);
        return copy;
    }
    public abstract string TypeName { get; }
    public int PlayerId;

    /// <summary>The issuing command's type (e.g. "StayCommand"), when known.</summary>
    public string? CommandType;

    /// <summary>The issuing command's Coordinates field, when it has one.</summary>
    public WorldCoordinates? CommandCoordinates;

    /// <summary>The issuing command's Origin field, when it has one.</summary>
    public WorldCoordinates? CommandOrigin;

    /// <param name="command">The command that pushed this action; some actions
    /// (RunDeferredAction) carry no targeting of their own and act on it.</param>
    public static GameAction FromJson(JsonElement a, JsonElement? command = null)
    {
        var type = a.GetProperty("action_type").GetString();
        GameAction action = type switch
        {
            "IncreaseScoreAction" => new IncreaseScoreAction(),
            "DecreaseScoreAction" => new DecreaseScoreAction(),
            "IncreaseCurrencyAction" => new IncreaseCurrencyAction(),
            "MoveAction" => new MoveAction(),
            "AttackAction" => new AttackAction(),
            "EndTurnAction" => new EndTurnAction(),
            "StartTurnAction" => new CoordinatesAction("StartTurnAction"),
            "TrainAction" => new TrainAction(),
            "BuildAction" => new BuildAction(),
            "ResearchAction" => new ResearchAction(),
            "IncreasePopulationAction" => new IncreasePopulationAction(),
            "DecreasePopulationAction" => new DecreasePopulationAction(),
            "KillUnitAction" => new KillUnitAction(),
            "HoudiniAction" => new HoudiniAction(),
            "DestroyResourceAction" => new DestroyResourceAction(),
            "EmbarkAction" => new EmbarkAction(),
            "DisembarkAction" => new DisembarkAction(),
            "CityLevelUpAction" => new CityLevelUpAction(),
            "CaptureCityAction" => new CaptureCityAction(),
            "ExpandCityAction" => new ExpandCityAction(),
            "HealAction" => new HealAction(),
            "RecoverAction" => new RecoverAction(),
            "ImprovementLevelUpAction" => new ImprovementLevelUpAction(),
            "UpgradeAction" => new UpgradeAction(),
            "ExamineRuinsAction" => new ExamineRuinsAction(),
            "CityRewardAction" => new CityRewardAction(),
            "UpdateRoutesAction" => new UpdateRoutesAction(),
            "UpdateCityConnectionsAction" => new UpdateCityConnectionsAction(),
            "ModifyProductionAction" => new ModifyProductionAction(),
            "ConnectCityAction" => new ConnectCityAction(),
            "DisconnectCityAction" => new DisconnectCityAction(),
            "PromoteAction" => new PromoteAction(),
            "WipePlayerAction" => new WipePlayerAction(),
            "RunDeferredAction" => new RunDeferredAction(),
            "ExploreAction" => new ExploreAction(),
            "RevealAction" => new RevealAction(),
            "MeetAction" => new MeetAction(),
            "ImprovementLevelDownAction" => new ImprovementLevelDownAction(),
            "CreateResourceAction" => new CreateResourceAction(),
            "ChangeCityConnectionAction" => new ChangeCityConnectionAction(),
            "FreezeTileAction" => new FreezeTileAction(),
            "ClimateChangeAction" => new ClimateChangeAction(),
            "FreezeUnitAction" => new FreezeUnitAction(),
            "BreakIceAction" => new BreakIceAction(),
            "BreakIceAreaAction" => new BreakIceAreaAction(),
            "PoisonUnitAction" => new PoisonUnitAction(),
            "BuildRoadAction" => new CoordinatesAction("BuildRoadAction"),
            "FloodTileAction" => new CoordinatesAction("FloodTileAction"),
            "BreakPeaceAction" or "PeaceTreatyAction" or "DestroyEmbassyAction" => new OpponentAction(type),
            "PeaceRequestResponseAction" => new PeaceResponseAction(),
            "HideAction" => new CoordinatesAction("HideAction"),
            "BoostAction" => new CoordinatesAction("BoostAction"),
            "FreezeAreaAction" => new CoordinatesAction("FreezeAreaAction"),
            "BoostOthersAction" => new CoordinatesAction("BoostOthersAction"),
            "HealOthersAction" => new CoordinatesAction("HealOthersAction"),
            "DisbandUnitAction" => new CoordinatesAction("DisbandUnitAction"),
            "ExplodeUnitAction" => new CoordinatesAction("ExplodeUnitAction"),
            "ConvertAction" => new ConvertAction(),
            "BubbleAction" => new BubbleAction(),
            "EatAction" => new EatAction(),
            "InfiltrateAction" => new InfiltrateAction(),
            "InfiltrationRewardAction" => new InfiltrationRewardAction(),
            "EstablishEmbassyAction" => new EstablishEmbassyAction(),
            "ReceiveDiplomacyMessageAction" => new ReceiveMessageAction(),
            "TaskCompletedAction" or "EnableTaskAction" => new Forward.TaskAction(type!),
            "ReselectAction" => new ReselectAction(),
            "DestroyImprovementAction" => new CoordinatesAction("DestroyImprovementAction"),
            "DecomposeAction" => new CoordinatesAction("DecomposeAction"),
            "ModifyScoreAction" => new ModifyScoreAction(),
            "ClearTileEffectAction" => new ClearTileEffectAction(),
            "EndCommandAction" or "GameOverAction" or "WipePlayerEndAction" => new CoordinatesAction(type!),
            _ => new UnmodelledAction(type!),
        };
        action.PlayerId = a.GetProperty("PlayerId").GetInt32();
        action.LoadFields(a);
        if (command is { ValueKind: JsonValueKind.Object } cmd)
        {
            action.CommandType = cmd.TryGetProperty("action_type", out var ct) ? ct.GetString() : null;
            if (cmd.TryGetProperty("Coordinates", out var cc) && cc.ValueKind == JsonValueKind.Object)
                action.CommandCoordinates = Coord(cmd, "Coordinates");
            if (cmd.TryGetProperty("Origin", out var co) && co.ValueKind == JsonValueKind.Object)
                action.CommandOrigin = Coord(cmd, "Origin");
        }
        return action;
    }

    protected abstract void LoadFields(JsonElement a);

    // Shared JSON readers
    protected static int Int(JsonElement a, string name) => a.GetProperty(name).GetInt32();

    protected static int? IntOrNull(JsonElement a, string name) =>
        a.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.Number ? v.GetInt32() : null;

    protected static WorldCoordinates Coord(JsonElement a, string name)
    {
        var c = a.GetProperty(name);
        return new WorldCoordinates(c.GetProperty("x").GetInt32(), c.GetProperty("y").GetInt32());
    }

    protected static List<WorldCoordinates> CoordList(JsonElement a, string name)
    {
        var list = new List<WorldCoordinates>();
        if (a.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.Array)
            foreach (var c in v.EnumerateArray())
                list.Add(new WorldCoordinates(c.GetProperty("x").GetInt32(), c.GetProperty("y").GetInt32()));
        return list;
    }
}

public sealed class IncreaseScoreAction : GameAction
{
    public override string TypeName => "IncreaseScoreAction";
    public int Amount;
    public WorldCoordinates Source;

    protected override void LoadFields(JsonElement a)
    {
        Amount = Int(a, "Amount");
        Source = Coord(a, "Source");
    }
}

public sealed class DecreaseScoreAction : GameAction
{
    public override string TypeName => "DecreaseScoreAction";
    public int Amount;
    public WorldCoordinates Source;

    protected override void LoadFields(JsonElement a)
    {
        Amount = Int(a, "Amount");
        Source = Coord(a, "Source");
    }
}

public sealed class IncreaseCurrencyAction : GameAction
{
    public override string TypeName => "IncreaseCurrencyAction";
    public int Amount;
    public WorldCoordinates? Source;

    protected override void LoadFields(JsonElement a)
    {
        Amount = Int(a, "Amount");
        Source = a.TryGetProperty("Source", out var s) && s.ValueKind == JsonValueKind.Object ? Coord(a, "Source") : null;
    }
}

public sealed class MoveAction : GameAction
{
    public override string TypeName => "MoveAction";
    public int UnitId;
    public List<WorldCoordinates> Path = new();
    public int Reason;

    protected override void LoadFields(JsonElement a)
    {
        UnitId = Int(a, "UnitId");
        Path = CoordList(a, "Path");
        Reason = IntOrNull(a, "Reason_Native") ?? 0;
    }
}

public sealed class AttackAction : GameAction
{
    public override string TypeName => "AttackAction";
    public WorldCoordinates Origin;
    public WorldCoordinates Target;
    public int Damage;
    public bool ShouldMoveToTarget;
    /// <summary>AttackAnimation: 1 Normal, 2 Splash (stomp/splash secondary hits).</summary>
    public int Animation;

    public const int AnimationSplash = 2;

    protected override void LoadFields(JsonElement a)
    {
        Origin = Coord(a, "Origin");
        Target = Coord(a, "Target");
        Damage = Int(a, "Damage");
        ShouldMoveToTarget = a.GetProperty("ShouldMoveToTarget").GetBoolean();
        Animation = IntOrNull(a, "Animation_Native") ?? 1;
    }
}

public sealed class EndTurnAction : GameAction
{
    public override string TypeName => "EndTurnAction";

    protected override void LoadFields(JsonElement a) { }
}

public sealed class TrainAction : GameAction
{
    public override string TypeName => "TrainAction";
    public WorldCoordinates Coordinates;
    public WorldCoordinates LookCoordinates;
    public int Type;
    public int Cost;
    public bool Aborted;

    protected override void LoadFields(JsonElement a)
    {
        Coordinates = Coord(a, "Coordinates");
        LookCoordinates = Coord(a, "LookCoordinates");
        Type = Int(a, "Type_Native");
        Cost = Int(a, "Cost");
        Aborted = a.TryGetProperty("trainActionAborted", out var ab) && ab.ValueKind == JsonValueKind.True;
    }
}

public sealed class BuildAction : GameAction
{
    public override string TypeName => "BuildAction";
    public WorldCoordinates Coordinates;
    public int Type;
    public bool DeductCost;

    protected override void LoadFields(JsonElement a)
    {
        Coordinates = Coord(a, "Coordinates");
        Type = Int(a, "Type_Native");
        DeductCost = a.GetProperty("DeductCost").GetBoolean();
    }
}

public sealed class ResearchAction : GameAction
{
    public override string TypeName => "ResearchAction";
    public int Type;
    public int Cost;

    protected override void LoadFields(JsonElement a)
    {
        Type = Int(a, "Type_Native");
        Cost = Int(a, "Cost");
    }
}

public sealed class IncreasePopulationAction : GameAction
{
    public override string TypeName => "IncreasePopulationAction";
    public WorldCoordinates Source;
    public WorldCoordinates? Target;

    protected override void LoadFields(JsonElement a)
    {
        Source = Coord(a, "Source");
        Target = a.TryGetProperty("Target", out var t) && t.ValueKind == JsonValueKind.Object ? Coord(a, "Target") : null;
    }
}

public sealed class DecreasePopulationAction : GameAction
{
    public override string TypeName => "DecreasePopulationAction";
    public WorldCoordinates Target;

    protected override void LoadFields(JsonElement a) => Target = Coord(a, "Target");
}

public sealed class KillUnitAction : GameAction
{
    public override string TypeName => "KillUnitAction";
    public WorldCoordinates Coordinates;

    protected override void LoadFields(JsonElement a) => Coordinates = Coord(a, "Coordinates");
}

/// <summary>Version 124 (2.18): pushed by ActionUtils.TrainUnitOnOccupiedSpace right after the KillUnitAction of an
/// occupant that cannot be pushed away, so it runs first. Its Execute is empty (a presentation cue); it reports
/// ActionType KillUnit and serializes as one, but a drained stack never holds it.</summary>
public sealed class HoudiniAction : GameAction
{
    public override string TypeName => "HoudiniAction";
    public WorldCoordinates Coordinates;

    protected override void LoadFields(JsonElement a) => Coordinates = Coord(a, "Coordinates");
}

public sealed class DestroyResourceAction : GameAction
{
    public override string TypeName => "DestroyResourceAction";
    public WorldCoordinates Coordinates;

    protected override void LoadFields(JsonElement a) => Coordinates = Coord(a, "Coordinates");
}

/// <summary>Adds Amount to the score of the city at Target (a Park city reward).</summary>
public sealed class ModifyScoreAction : GameAction
{
    public override string TypeName => "ModifyScoreAction";
    public WorldCoordinates Target;
    public int Amount;

    protected override void LoadFields(JsonElement a) { Target = Coord(a, "Target"); Amount = Int(a, "Amount"); }
}

/// <summary>Removes one tile effect (flooding, algae) from Target, usually spending the unit standing there.</summary>
public sealed class ClearTileEffectAction : GameAction
{
    public override string TypeName => "ClearTileEffectAction";
    public WorldCoordinates Target;
    public int Effect;
    public bool TriggeredByUnit;

    protected override void LoadFields(JsonElement a)
    {
        Target = Coord(a, "Target");
        Effect = Int(a, "Effect_Native");
        TriggeredByUnit = a.TryGetProperty("TriggeredByUnit", out var t) && t.ValueKind == JsonValueKind.True;
    }
}

public sealed class EmbarkAction : GameAction
{
    public override string TypeName => "EmbarkAction";
    public WorldCoordinates Coordinates;

    protected override void LoadFields(JsonElement a) => Coordinates = Coord(a, "Coordinates");
}

public sealed class DisembarkAction : GameAction
{
    public override string TypeName => "DisembarkAction";
    public WorldCoordinates Coordinates;

    protected override void LoadFields(JsonElement a) => Coordinates = Coord(a, "Coordinates");
}

public sealed class CityLevelUpAction : GameAction
{
    public override string TypeName => "CityLevelUpAction";
    public WorldCoordinates Coordinates;

    protected override void LoadFields(JsonElement a) => Coordinates = Coord(a, "Coordinates");
}

public sealed class CaptureCityAction : GameAction
{
    public override string TypeName => "CaptureCityAction";
    public WorldCoordinates Coordinates;
    public int OldOwnerId;
    public WorldCoordinates? PreviousHomeTown;
    public int Score;

    protected override void LoadFields(JsonElement a)
    {
        Coordinates = Coord(a, "Coordinates");
        OldOwnerId = Int(a, "OldOwnerId");
        PreviousHomeTown = a.TryGetProperty("PreviousHomeTown", out var p) && p.ValueKind == JsonValueKind.Object ? Coord(a, "PreviousHomeTown") : null;
        Score = Int(a, "Score");
    }
}

public sealed class ExpandCityAction : GameAction
{
    public override string TypeName => "ExpandCityAction";
    public WorldCoordinates Coordinates;
    public WorldCoordinates? PreviousHomeTown;
    public int Score;

    protected override void LoadFields(JsonElement a)
    {
        Coordinates = Coord(a, "Coordinates");
        PreviousHomeTown = a.TryGetProperty("PreviousHomeTown", out var p) && p.ValueKind == JsonValueKind.Object ? Coord(a, "PreviousHomeTown") : null;
        Score = Int(a, "Score");
    }
}

public sealed class HealAction : GameAction
{
    public override string TypeName => "HealAction";
    public WorldCoordinates Coordinates;
    public int HealAmount;
    public int FixedHealAmount;

    protected override void LoadFields(JsonElement a)
    {
        Coordinates = Coord(a, "Coordinates");
        HealAmount = IntOrNull(a, "HealAmount") ?? 0;
        FixedHealAmount = IntOrNull(a, "FixedHealAmount") ?? 0;
    }
}

public sealed class RecoverAction : GameAction
{
    public override string TypeName => "RecoverAction";
    public WorldCoordinates Coordinates;

    protected override void LoadFields(JsonElement a) => Coordinates = Coord(a, "Coordinates");
}

public sealed class ImprovementLevelUpAction : GameAction
{
    public override string TypeName => "ImprovementLevelUpAction";
    public WorldCoordinates Coordinates;

    protected override void LoadFields(JsonElement a) => Coordinates = Coord(a, "Coordinates");
}

public sealed class UpgradeAction : GameAction
{
    public override string TypeName => "UpgradeAction";
    public WorldCoordinates Coordinates;
    public int Type;
    public int Cost;

    protected override void LoadFields(JsonElement a)
    {
        Coordinates = Coord(a, "Coordinates");
        Type = Int(a, "Type_Native");
        Cost = Int(a, "Cost");
    }
}

public sealed class ExamineRuinsAction : GameAction
{
    public override string TypeName => "ExamineRuinsAction";
    public WorldCoordinates Coordinates;
    public int Reward;

    protected override void LoadFields(JsonElement a)
    {
        Coordinates = Coord(a, "Coordinates");
        Reward = Int(a, "Reward_Native");
    }
}

public sealed class CityRewardAction : GameAction
{
    public override string TypeName => "CityRewardAction";
    public WorldCoordinates Coordinates;
    public int Reward;

    protected override void LoadFields(JsonElement a)
    {
        Coordinates = Coord(a, "Coordinates");
        Reward = Int(a, "Reward_Native");
    }
}

public sealed class UpdateRoutesAction : GameAction
{
    public override string TypeName => "UpdateRoutesAction";
    public bool SkipConnections;
    public List<WorldCoordinates> NewRoutePathTiles = new();

    protected override void LoadFields(JsonElement a) => NewRoutePathTiles = CoordList(a, "newRoutePathTiles");
}

public sealed class UpdateCityConnectionsAction : GameAction
{
    public override string TypeName => "UpdateCityConnectionsAction";
    public List<int> PlayersToUpdate = new();
    protected override void LoadFields(JsonElement a)
    {
        if(a.TryGetProperty("playersToUpdate",out var players) && players.ValueKind==JsonValueKind.Array)
            PlayersToUpdate=players.EnumerateArray().Select(p=>p.GetInt32()).ToList();
    }
}

public sealed class ReselectAction : GameAction
{
    public override string TypeName=>"ReselectAction";
    public int UnitId;
    protected override void LoadFields(JsonElement a)=>UnitId=Int(a,"UnitId");
}

public sealed class RevealAction:GameAction
{
    public override string TypeName=>"RevealAction";
    public WorldCoordinates Origin;
    public WorldCoordinates Coordinates;
    protected override void LoadFields(JsonElement a) {Origin=Coord(a,"Origin");Coordinates=Coord(a,"Coordinates");}
}

public sealed class ModifyProductionAction : GameAction
{
    public override string TypeName => "ModifyProductionAction";
    public int Amount;
    public WorldCoordinates Source;

    protected override void LoadFields(JsonElement a)
    {
        Amount = Int(a, "Amount");
        Source = Coord(a, "Source");
    }
}

public sealed class ConnectCityAction : GameAction
{
    public override string TypeName => "ConnectCityAction";
    public WorldCoordinates Coordinates;

    protected override void LoadFields(JsonElement a) => Coordinates = Coord(a, "Coordinates");
}

public sealed class DisconnectCityAction : GameAction
{
    public override string TypeName => "DisconnectCityAction";
    public WorldCoordinates Coordinates;

    protected override void LoadFields(JsonElement a) => Coordinates = Coord(a, "Coordinates");
}

public sealed class PromoteAction : GameAction
{
    public override string TypeName => "PromoteAction";
    public WorldCoordinates Coordinates;

    protected override void LoadFields(JsonElement a) => Coordinates = Coord(a, "Coordinates");
}

public sealed class WipePlayerAction : GameAction
{
    public override string TypeName => "WipePlayerAction";
    public int TargetPlayerId;

    protected override void LoadFields(JsonElement a) => TargetPlayerId = Int(a, "TargetPlayerId");
}

public sealed class RunDeferredAction : GameAction
{
    public override string TypeName => "RunDeferredAction";
    public bool DebugDidExecute;

    protected override void LoadFields(JsonElement a) =>
        DebugDidExecute = a.TryGetProperty("debugDidExecute", out var d) && d.ValueKind == JsonValueKind.True;
}

public sealed class ExploreAction : GameAction
{
    public override string TypeName => "ExploreAction";
    public WorldCoordinates Coordinates;

    protected override void LoadFields(JsonElement a) => Coordinates = Coord(a, "Coordinates");
}

public sealed class MeetAction : GameAction
{
    public override string TypeName => "MeetAction";
    public int OtherPlayerId;
    public WorldCoordinates Coordinates;
    public int Tech;
    public int RewardMultiplier;

    protected override void LoadFields(JsonElement a)
    {
        OtherPlayerId = Int(a, "OtherPlayerId");
        Coordinates = Coord(a, "Coordinates");
        Tech = IntOrNull(a, "Tech_Native") ?? 0;
        RewardMultiplier = IntOrNull(a, "RewardMultiplier") ?? 0;
    }
}

public sealed class ImprovementLevelDownAction : GameAction
{
    public override string TypeName => "ImprovementLevelDownAction";
    public WorldCoordinates Coordinates;
    public int Amount;

    protected override void LoadFields(JsonElement a)
    {
        Coordinates = Coord(a, "Coordinates");
        Amount = IntOrNull(a, "Amount") ?? 1;
    }
}

public sealed class CreateResourceAction : GameAction
{
    public override string TypeName => "CreateResourceAction";
    public WorldCoordinates Coordinates;
    public int Type;
    public int Reason;

    protected override void LoadFields(JsonElement a)
    {
        Coordinates = Coord(a, "Coordinates");
        Type = Int(a, "Type_Native");
        Reason = IntOrNull(a, "Reason_Native") ?? 0;
    }
}

public sealed class ChangeCityConnectionAction : GameAction
{
    public override string TypeName => "ChangeCityConnectionAction";
    public WorldCoordinates Coordinates;

    protected override void LoadFields(JsonElement a) => Coordinates = Coord(a, "Coordinates");
}

public sealed class FreezeTileAction : GameAction
{
    public override string TypeName => "FreezeTileAction";
    public WorldCoordinates Coordinates;

    protected override void LoadFields(JsonElement a) => Coordinates = Coord(a, "Coordinates");
}

public sealed class ClimateChangeAction : GameAction
{
    public override string TypeName => "ClimateChangeAction";
    public WorldCoordinates Coordinates;
    public int Climate;

    protected override void LoadFields(JsonElement a)
    {
        Coordinates = Coord(a, "Coordinates");
        Climate = Int(a, "Climate_Native");
    }
}

/// <summary>Freezes the unit on Target (Origin is (-1,-1) for area freezes).</summary>
public sealed class FreezeUnitAction : GameAction
{
    public override string TypeName => "FreezeUnitAction";
    public WorldCoordinates Origin;
    public WorldCoordinates Target;
    public int Damage;

    protected override void LoadFields(JsonElement a)
    {
        Origin = Coord(a, "Origin");
        Target = Coord(a, "Target");
        Damage = IntOrNull(a,"Damage") ?? 0;
    }
}

public sealed class BreakIceAction : GameAction
{
    public override string TypeName => "BreakIceAction";
    public WorldCoordinates Coordinates;

    protected override void LoadFields(JsonElement a) => Coordinates = Coord(a, "Coordinates");
}

/// <summary>A unit breaking the ice around it; pushes one BreakIceAction per tile.</summary>
public sealed class BreakIceAreaAction : GameAction
{
    public override string TypeName => "BreakIceAreaAction";
    public WorldCoordinates Coordinates;
    public int Radius;

    protected override void LoadFields(JsonElement a)
    {
        Coordinates = Coord(a, "Coordinates");
        Radius = IntOrNull(a, "Radius") ?? 1;
    }
}

public sealed class PoisonUnitAction : GameAction
{
    public override string TypeName => "PoisonUnitAction";
    public WorldCoordinates Origin;
    public WorldCoordinates Target;

    protected override void LoadFields(JsonElement a)
    {
        Origin = Coord(a, "Origin");
        Target = Coord(a, "Target");
    }
}

/// <summary>An action whose only field of interest is Coordinates (absent: null).</summary>
public sealed class CoordinatesAction : GameAction
{
    private readonly string _typeName;

    public CoordinatesAction(string typeName) => _typeName = typeName;

    public override string TypeName => _typeName;
    public WorldCoordinates? Coordinates;
    /// <summary>DisbandUnitAction.GetPaid: the owner gets half the unit's cost back. Breaking peace disbands the
    /// breaker's units inside the other player's borders unpaid (BreakPeaceAction.Execute).</summary>
    public bool GetPaid = true;
    /// <summary>FreezeAreaAction: the radius, whether units freeze too, and whether only the player's own tiles do
    /// (a move or the command: 1, yes, no; a Polaris city's border growth: its border, no, yes).</summary>
    public int Radius = 1;
    public bool FreezeUnits = true, OnlyOwnedTiles;

    protected override void LoadFields(JsonElement a)
    {
        Coordinates = a.TryGetProperty("Coordinates", out var c) && c.ValueKind == JsonValueKind.Object
            ? Coord(a, "Coordinates") : null;
        if (a.TryGetProperty("Radius", out var radius) && radius.ValueKind == JsonValueKind.Number) Radius = radius.GetInt32();
        if (a.TryGetProperty("FreezeUnits", out var units) && units.ValueKind is JsonValueKind.True or JsonValueKind.False) FreezeUnits = units.GetBoolean();
        if (a.TryGetProperty("OnlyOwnedTiles", out var owned) && owned.ValueKind is JsonValueKind.True or JsonValueKind.False) OnlyOwnedTiles = owned.GetBoolean();
        if (a.TryGetProperty("GetPaid", out var paid) && paid.ValueKind is JsonValueKind.True or JsonValueKind.False)
            GetPaid = paid.GetBoolean();
    }
}

public sealed class ConvertAction : GameAction
{
    public override string TypeName => "ConvertAction";
    public WorldCoordinates Origin;
    public WorldCoordinates Target;

    protected override void LoadFields(JsonElement a)
    {
        Origin = Coord(a, "Origin");
        Target = Coord(a, "Target");
    }
}

public sealed class BubbleAction : GameAction
{
    public override string TypeName => "BubbleAction";
    public bool AddBubble;
    public int UnitId;

    protected override void LoadFields(JsonElement a)
    {
        AddBubble = a.TryGetProperty("AddBubble", out var b) && b.ValueKind == JsonValueKind.True;
        UnitId = Int(a, "UnitId");
    }
}

/// <summary>A centipede eating: it grows a new segment behind it.</summary>
public sealed class EatAction : GameAction
{
    public override string TypeName => "EatAction";
    public int Eater;

    protected override void LoadFields(JsonElement a) => Eater = Int(a, "Eater");
}

public sealed class InfiltrateAction : GameAction
{
    public override string TypeName => "InfiltrateAction";
    public WorldCoordinates Origin;
    public WorldCoordinates Target;

    protected override void LoadFields(JsonElement a)
    {
        Origin = Coord(a, "Origin");
        Target = Coord(a, "Target");
    }
}

public sealed class InfiltrationRewardAction : GameAction
{
    public override string TypeName => "InfiltrationRewardAction";
    public WorldCoordinates Coordinates;
    public int Reward;
    public int UnitType;

    protected override void LoadFields(JsonElement a)
    {
        Coordinates = Coord(a, "Coordinates");
        Reward = IntOrNull(a, "Reward_Native") ?? 0;
        UnitType = IntOrNull(a, "UnitType_Native") ?? 0;
    }
}

public sealed class ReceiveMessageAction : GameAction
{
    public override string TypeName=>"ReceiveDiplomacyMessageAction";
    public int SenderId,MessageType;
    protected override void LoadFields(JsonElement a) {SenderId=Int(a,"SenderId");MessageType=Int(a,"MessageType_Native");}
}

public sealed class EstablishEmbassyAction : GameAction
{
    public override string TypeName => "EstablishEmbassyAction";
    public int OpponentId;
    protected override void LoadFields(JsonElement a) => OpponentId = Int(a, "OpponentId");
}

public sealed class OpponentAction(string name) : GameAction
{
    public override string TypeName => name;
    public int OpponentId;
    protected override void LoadFields(JsonElement a) => OpponentId = Int(a,"OpponentId");
}

public sealed class PeaceResponseAction : GameAction
{
    public override string TypeName => "PeaceRequestResponseAction";
    public int SenderId;
    public bool Accepted;
    protected override void LoadFields(JsonElement a)
    {
        SenderId = Int(a,"SenderId");
        Accepted = a.GetProperty("Accepted").GetBoolean();
    }
}

/// <summary>
/// An action type the engine emitted that polysharp does not model yet. It
/// raises an execution error so missing mechanics cannot count as parity.
/// </summary>
public sealed class UnmodelledAction : GameAction
{
    private readonly string _typeName;

    public UnmodelledAction(string typeName) => _typeName = typeName;

    public override string TypeName => _typeName;

    protected override void LoadFields(JsonElement a) { }
}
