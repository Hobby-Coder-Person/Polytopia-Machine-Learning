using System.Text.Json;
using Polysharp.Core.Actions;
using Polysharp.Core.Model;

namespace Polysharp.Core.Commands;

/// <summary>
/// A player command as the oracle records it (CommandBase fields by name).
/// Only the fields the command-level rules need are parsed.
/// </summary>
public sealed class GameCommand
{
    public string Type = "";
    public int PlayerId;
    public int? UnitId;
    public WorldCoordinates? Coordinates;
    public WorldCoordinates? Origin;
    public WorldCoordinates? Target;
    public int? DataType;
    public int? Reward;
    public int? OpponentId;
    public bool? Accepted;
    /// <summary>ClearTileEffectCommand.Effect (TileData.EffectType).</summary>
    public int? Effect;
    public WorldCoordinates? From;
    public WorldCoordinates? To;

    public static GameCommand FromJson(JsonElement c)
    {
        static WorldCoordinates? Coord(JsonElement e, string name) =>
            e.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.Object
                ? new WorldCoordinates(v.GetProperty("x").GetInt32(), v.GetProperty("y").GetInt32())
                : null;

        return new GameCommand
        {
            Type = c.GetProperty("action_type").GetString() ?? "",
            PlayerId = c.TryGetProperty("PlayerId", out var p) && p.ValueKind == JsonValueKind.Number ? p.GetInt32() : 0,
            UnitId = c.TryGetProperty("UnitId", out var u) && u.ValueKind == JsonValueKind.Number ? u.GetInt32() : null,
            Coordinates = Coord(c, "Coordinates"),
            Origin = Coord(c, "Origin"),
            Target = Coord(c, "Target"),
            From=Coord(c,"From"),To=Coord(c,"To"),
            DataType=c.TryGetProperty("Type_Native",out var dt) ? dt.GetInt32():null,
            Reward=c.TryGetProperty("Reward_Native",out var rw) ? rw.GetInt32():null,
            OpponentId=c.TryGetProperty("OpponentId",out var op) ? op.GetInt32():null,
            Accepted=c.TryGetProperty("Accepted",out var ac) ? ac.GetBoolean():null,
            Effect=c.TryGetProperty("Effect_Native",out var ef) && ef.ValueKind==JsonValueKind.Number ? ef.GetInt32():null,
        };
    }
}

/// <summary>
/// What a command does itself, in CommandBase.Execute, before the actions it
/// pushes run. Calibrated from schema-2.2 traces, which record these changes
/// as a "CommandExecute" pseudo-action instead of folding them into the first
/// action (tools/oracle_trace.py).
/// </summary>
public static class CommandExecutor
{
    public static void Execute(GameState s, GameCommand c)
    {
        switch (c.Type)
        {
            case "MoveCommand":
                if (FindUnit(s, c.UnitId) is { } mover) mover.Moved = true;
                break;

            case "AttackCommand":
                // AttackCommand.ExecuteDefault (read off the native code). Infiltrators
                // exhaust themselves and record the attack on the city's owner.
                if (UnitFor(s, c.UnitId, c.Origin) is { } attacker)
                {
                    var data = s.Data!;
                    var targetTile = c.Target is { } t ? s.Tile(t) : null;
                    if (data.UnitHasAbility(attacker.Type, "infiltrate")
                        || attacker.Passenger is { } carried && data.UnitHasAbility(carried.Type, "infiltrate"))
                    {
                        attacker.Attacked = true;
                        attacker.Moved = true;
                        if (targetTile != null) Rules.Diplomacy.RecordAttack(s, attacker.Owner, targetTile.Owner);
                        break;
                    }
                    // Battle prediction: an empty target counts as defeated, with no advance.
                    var defeated = true;
                    var moveToTarget = false;
                    if (targetTile?.Unit is { } defender && !Rules.Movement.HasActivePeaceTreaty(s, defender, c.PlayerId))
                    {
                        Rules.Diplomacy.RecordAttack(s, attacker.Owner, defender.Owner);
                        var damage = Rules.Combat.AttackDamage(s, attacker, defender);
                        defeated = damage >= defender.Hp;
                        moveToTarget = Rules.Movement.ShouldMoveToTarget(s, attacker, defender, damage);
                    }
                    // Escape restores movement. Skaters may retreat only when their
                    // post-combat position is on ice.
                    var escapes = data.UnitHasAbility(attacker.Type, "escape");
                    attacker.Moved = !escapes;
                    if (escapes && data.UnitHasAbility(attacker.Type, "skate"))
                    {
                        var end = moveToTarget && c.Target is { } advance ? advance : new WorldCoordinates(attacker.X, attacker.Y);
                        attacker.Moved = s.Tile(end).Terrain != TerrainIce;
                    }
                    if (!attacker.HasEffect(7)) attacker.Attacked = true;
                    else attacker.RemoveEffect(7);
                    // A persisting kill keeps the attack when another target is in range of
                    // where the attacker ends up (hidden tiles count when it sees that far).
                    if (defeated && data.UnitHasAbility(attacker.Type, "persist") && c.Target is { } target)
                    {
                        var position = moveToTarget ? target : c.Origin ?? new WorldCoordinates(attacker.X, attacker.Y);
                        var range = data.UnitCombat[attacker.Type].Range;
                        var includeHidden = Rules.Movement.SightRange(s, attacker.Type) >= range;
                        if (Rules.Movement.AttackOptionsAtPosition(s, c.PlayerId, position, range, includeHidden).Any(o => o != target))
                            attacker.Attacked = false;
                    }
                }
                break;

            case "CaptureCommand":
                if (UnitFor(s, c.UnitId, c.Coordinates) is { } captor)
                {
                    captor.Moved = true;
                    captor.RemoveEffect(7);   // a capture spends a double-ready unit's extra action too (fuzz_r2 g000038 seq 2481)
                    captor.Attacked = true;
                    var followerId = captor.Follower;
                    var seen = new HashSet<int>();
                    while (followerId != 0 && seen.Add(followerId) && FindUnit(s, followerId) is { } follower)
                    {
                        follower.Moved = true;
                        follower.Attacked = true;
                        followerId = follower.Follower;
                    }
                }
                break;

            case "StayCommand":
                if (c.Coordinates is { } at && s.UnitAt(at) is { } stayer)
                {
                    stayer.Moved = true;
                    stayer.Attacked = true;
                }
                break;

            case "FreezeAreaCommand":
            case "HealOthersCommand":
            case "SwarmCommand":
            case "BreakIceCommand":
                if (c.Coordinates is { } breakAt && s.UnitAt(breakAt) is { } breaker)
                {
                    breaker.Moved = true;
                    breaker.Attacked = true;
                }
                break;

            case "EndTurnCommand":
                // The ending player's units are readied for their next turn,
                // remember where they ended this one, and thaw (with passengers).
                foreach (var u in s.AllUnits())
                    if (u.Owner == c.PlayerId)
                    {
                        u.Moved = false;
                        u.Attacked = false;
                        u.PrevEnd = new WorldCoordinates(u.X, u.Y);
                        u.RemoveEffect(EffectFrozen);
                        u.RemoveEffect(5);
                        u.Passenger?.RemoveEffect(EffectFrozen);
                        if(s.Data?.UnitHasAbility(u.Type,"doubleattack")==true && !u.HasEffect(7)) u.Effects.Add(7);
                    }
                ActionExecutor.UpdateTentacles(s);    // thawed Jellies regain their zones
                break;
        }
    }

    private const int TerrainIce = 6;
    private const int EffectFrozen = 0;

    private static UnitState? UnitFor(GameState s, int? unitId, WorldCoordinates? at) =>
        FindUnit(s, unitId) ?? (at is { } c ? s.UnitAt(c) : null);

    private static UnitState? FindUnit(GameState s, int? unitId)
    {
        if (unitId is not { } id) return null;
        foreach (var u in s.AllUnits())
            if (u.Id == id) return u;
        return null;
    }
}
