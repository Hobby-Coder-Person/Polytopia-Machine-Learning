using System.Text.Json;
using Polysharp.Core.Model;

namespace Polysharp.Core.IO;

/// <summary>
/// Loads and applies oracle-trace state records. A tile record in a trace is
/// authoritative and complete: every field present is the field's true value,
/// and <c>unit_details</c>/<c>improvement_details</c> being absent or null
/// means the tile has no unit/improvement. Player records likewise replace
/// the whole player. Schema-v2 fields (unit home/passenger/effects, tile
/// had_route/explored_by/tile_effects, ...) are loaded when present; v1 traces
/// leave them at their defaults and the differ skips them.
/// </summary>
public static class TraceStateIO
{
    public static GameState LoadSnapshot(JsonElement snap, GameLogicData data)
    {
        var s = new GameState { Data = data };
        s.Sequence = snap.GetProperty("sequence").GetInt32();
        s.WorldSeed = snap.GetProperty("world_seed").GetInt32();
        s.Turn = snap.GetProperty("turn").GetInt32();
        s.ActivePlayerId = snap.GetProperty("active_player_id").GetInt32();
        s.CurrentCommandIndex = snap.TryGetProperty("current_command_index", out var cci) ? cci.GetInt32() : 0;
        s.Phase = snap.GetProperty("phase").GetInt32();
        s.Width = snap.GetProperty("map_width").GetInt32();
        s.Height = snap.GetProperty("map_height").GetInt32();
        if(snap.TryGetProperty("rules_version",out var rules)) s.RulesVersion=rules.GetInt32();
        if(snap.TryGetProperty("game_rules",out var gameRules))
        {
            s.TurnLimit=GetIntOrNull(gameRules,"TurnLimit") ?? 0;
            s.ScoreLimit=GetIntOrNull(gameRules,"ScoreLimit") ?? 0;
            s.WinByCapital=gameRules.TryGetProperty("WinByCapital",out var capital) && capital.GetBoolean();
            s.WinByExtermination=gameRules.TryGetProperty("WinByExtermination",out var extermination) && extermination.GetBoolean();
            s.PlayerDeathCondition=GetIntOrNull(gameRules,"PlayerDeathCondition_Native") ?? 0;
        }
        if(snap.TryGetProperty("settings",out var settings))
        {
            s.GameMode=GetIntOrNull(settings,"baseGameMode_Native") ?? 1;
            s.GameType=GetIntOrNull(settings,"GameType_Native") ?? 0;
        }
        if(snap.TryGetProperty("pending_actions",out var pending))
            foreach(var action in pending.EnumerateArray()) s.PendingActions.Add(PendingAction(action));
        if(snap.TryGetProperty("pending_triggers",out var triggers))
            foreach(var trigger in triggers.EnumerateArray())
            {
                var coordinates=trigger.GetProperty("coordinates");
                s.PendingTriggers.Add(new PendingTrigger(trigger.GetProperty("playerId").GetInt32(),trigger.GetProperty("opponentId").GetInt32(),
                    trigger.GetProperty("type_Native").GetInt32(),new(coordinates.GetProperty("x").GetInt32(),coordinates.GetProperty("y").GetInt32())));
            }

        foreach (var p in snap.GetProperty("players").EnumerateArray())
        {
            var player = LoadPlayer(p);
            s.Players[player.Id] = player;
        }

        s.Grid = new TileData[s.Width * s.Height];
        foreach (var t in snap.GetProperty("map_grid").EnumerateArray())
        {
            s.FogKnown |= t.TryGetProperty("explored_by", out _);
            var tile = LoadTile(t);
            tile.ContinentTribe = tile.Climate;
            s.Grid[tile.Y * s.Width + tile.X] = tile;
        }
        for (var i = 0; i < s.Grid.Length; i++)
            s.Grid[i] ??= new TileData { X = i % s.Width, Y = i / s.Width };

        if (snap.TryGetProperty("current_unit_id", out var cuid))
        {
            s.CurrentUnitId = cuid.GetInt32();
            s.CurrentUnitIdKnown = true;
        }
        else
        {
            // v1: estimate as the highest id on the board (init states are
            // post-starting-unit spawn).
            foreach (var u in s.AllUnits()) s.CurrentUnitId = Math.Max(s.CurrentUnitId, u.Id);
        }

        return s;
    }

    public static PlayerState LoadPlayer(JsonElement p)
    {
        var player = new PlayerState
        {
            Id = p.GetProperty("id").GetInt32(),
            Handicap=GetIntOrNull(p,"handicap") ?? 1,
            Stars = p.GetProperty("stars").GetInt32(),
            Score = p.GetProperty("score").GetInt32(),
            TribeId = p.GetProperty("tribe_id").GetInt32(),
            Cities = p.GetProperty("cities").GetInt32(),
            Kills = p.GetProperty("kills").GetInt32(),
            Casualties = p.GetProperty("casualties").GetInt32(),
            ResignedTurn = p.GetProperty("resigned_turn").GetInt32(),
            KilledTurn = p.GetProperty("killed_turn").GetInt32(),
            AutoPlay = p.GetProperty("auto_play").GetBoolean(),
            EndScore = GetIntOrNull(p, "end_score") ?? 0,
            WipeOuts = GetIntOrNull(p, "wipe_outs") ?? 0,
            KillerId = GetIntOrNull(p, "killer_id") ?? 0,
        };
        var sp = p.GetProperty("start_pos");
        player.StartPos = new WorldCoordinates(sp.GetProperty("x").GetInt32(), sp.GetProperty("y").GetInt32());
        ReadIntList(p, "unlocked_technologies", player.UnlockedTechnologies);
        ReadIntList(p, "known_players", player.KnownPlayers);
        if(p.TryGetProperty("tasks",out var tasks))
            foreach(var task in tasks.EnumerateArray()) player.Tasks.Add(new(task.GetProperty("native_type").GetString()!,task.GetProperty("IsStarted").GetBoolean(),task.GetProperty("IsCompleted").GetBoolean(),GetIntOrNull(task,"Kills") ?? GetIntOrNull(task,"Turns") ?? GetIntOrNull(task,"converts") ?? 0));
        if(p.TryGetProperty("messages",out var messages))
            foreach(var message in messages.EnumerateArray()) player.Messages.Add(new(message.GetProperty("Type_Native").GetInt32(),message.GetProperty("Sender").GetInt32()));
        ReadIntList(p, "built_unique_improvements", player.BuiltUniqueImprovements);
        if (p.TryGetProperty("relations", out var relations))
        {
            player.RelationsKnown = true;
            foreach (var relation in relations.EnumerateObject())
                player.Relations[int.Parse(relation.Name)] = LoadRelation(relation.Value);
        }
        return player;
    }

    public static DiplomacyRelation LoadRelation(JsonElement r) => new(
        r.GetProperty("State").GetInt32(), r.GetProperty("LastAttackTurn").GetInt32(),
        r.GetProperty("EmbassyLevel").GetInt32(), r.GetProperty("LastPeaceBrokenTurn").GetInt32(),
        r.GetProperty("FirstMeet").GetInt32(), r.GetProperty("EmbassyBuildTurn").GetInt32(),
        r.GetProperty("PreviousAttackTurn").GetInt32());

    public static TileData LoadTile(JsonElement t)
    {
        var tile = new TileData { X = t.GetProperty("x").GetInt32(), Y = t.GetProperty("y").GetInt32() };
        FillTile(tile, t);
        return tile;
    }

    private static void FillTile(TileData tile, JsonElement t)
    {
        tile.Terrain = t.GetProperty("terrain").GetInt32();
        tile.Climate = t.GetProperty("climate").GetInt32();
        tile.Altitude = t.GetProperty("altitude").GetInt32();
        tile.Owner = t.GetProperty("owner").GetInt32();
        tile.Road = t.GetProperty("road").GetBoolean();
        tile.WaterRoute = t.GetProperty("water_route").GetBoolean();
        tile.HadRoute = t.TryGetProperty("had_route", out var hr) && hr.ValueKind == JsonValueKind.True;
        tile.ExploredBy.Clear();
        ReadIntList(t, "explored_by", tile.ExploredBy);
        tile.Effects.Clear();
        ReadIntList(t, "tile_effects", tile.Effects);
        tile.CapitalOf = GetIntOrNull(t, "capital_of");
        tile.Resource = GetIntOrNull(t, "resource");
        tile.RulingCity = GetCoordsOrNull(t, "ruling_city");
        tile.Improvement = t.TryGetProperty("improvement_details", out var imp) && imp.ValueKind == JsonValueKind.Object
            ? LoadImprovement(imp)
            : null;
        tile.Unit = t.TryGetProperty("unit_details", out var u) && u.ValueKind == JsonValueKind.Object
            ? LoadUnit(u)
            : null;
    }

    public static ImprovementState LoadImprovement(JsonElement i)
    {
        var imp = new ImprovementState
        {
            Type = i.GetProperty("type").GetInt32(),
            Level = i.GetProperty("level").GetInt32(),
            Growth = i.GetProperty("growth").GetInt32(),
            Xp = i.GetProperty("xp").GetInt32(),
            Production = i.GetProperty("production").GetInt32(),
            BaseScore = i.GetProperty("base_score").GetInt32(),
            BorderSize = i.GetProperty("border_size").GetInt32(),
            FoundedTurn = i.GetProperty("founded_turn").GetInt32(),
            Founder = i.GetProperty("founder").GetInt32(),
            Owner = i.GetProperty("owner").GetInt32(),
            Upgrade = i.GetProperty("upgrade").GetInt32(),
            ConnectedToCapitalOfPlayer = i.GetProperty("connected_to_capital_of_player").GetInt32(),
        };
        ReadIntList(i, "rewards", imp.Rewards);
        ReadIntList(i, "effects", imp.Effects);
        return imp;
    }

    public static UnitState LoadUnit(JsonElement u)
    {
        var unit = new UnitState
        {
            Id = u.GetProperty("unit_id_native").GetInt32(),
            Owner = u.GetProperty("owner").GetInt32(),
            Type = u.GetProperty("unit_type").GetInt32(),
            Hp = u.GetProperty("hp").GetInt32(),
            PromotionLevel = u.GetProperty("promotion_level").GetInt32(),
            IsVeteran = u.GetProperty("is_veteran").GetBoolean(),
            Xp = u.GetProperty("xp").GetInt32(),
            Moved = u.GetProperty("moved").GetBoolean(),
            Attacked = u.GetProperty("attacked").GetBoolean(),
            CreatedTurn = u.GetProperty("created_turn").GetInt32(),
            Direction=u.TryGetProperty("direction",out var direction)?direction.GetInt32():0,
            DirectionKnown=u.TryGetProperty("direction",out _),
            X = u.GetProperty("x").GetInt32(),
            Y = u.GetProperty("y").GetInt32(),
            Home = GetCoordsOrNull(u, "home") ?? default,
            PrevEnd = GetCoordsOrNull(u, "prev_end") ?? default,
            Leader = GetIntOrNull(u, "leader") ?? 0,
            Follower = GetIntOrNull(u, "follower") ?? 0,
            TempExplorer = u.TryGetProperty("temp_explorer", out var te) && te.ValueKind == JsonValueKind.True,
        };
        ReadIntList(u, "effects", unit.Effects);
        if (u.TryGetProperty("passenger", out var pu) && pu.ValueKind == JsonValueKind.Object)
            unit.Passenger = LoadUnit(pu);
        return unit;
    }

    /// <summary>Apply one full tile record from a map_delta.</summary>
    public static void ApplyTileRecord(GameState s, JsonElement t)
    {
        var tile = s.Tile(new WorldCoordinates(t.GetProperty("x").GetInt32(), t.GetProperty("y").GetInt32()));
        FillTile(tile, t);
    }

    public static void ApplyPlayerRecord(GameState s, JsonElement p)
    {
        var player = LoadPlayer(p);
        // Action records leave tasks and messages out (schema 2.5 sends them in 'hidden' records): keep the known ones.
        if (s.Players.TryGetValue(player.Id, out var known))
        {
            if (!p.TryGetProperty("tasks", out _)) player.Tasks.AddRange(known.Tasks);
            if (!p.TryGetProperty("messages", out _)) player.Messages.AddRange(known.Messages);
        }
        s.Players[player.Id] = player;
    }

    /// <summary>
    /// A schema 2.5 'hidden' record (tools/oracle_trace.py --hidden), written before each command: the engine's
    /// tasks and messages per player, its action stack, its pending command triggers and its command counter.
    /// </summary>
    /// <summary>A stacked engine action; a scout's pending ScoutMoveAction becomes the forward simulator's own,
    /// carrying its position, remaining moves, seed and path.</summary>
    static Actions.GameAction PendingAction(JsonElement a)
    {
        // The engine's UpdateRoutesAction never updates connections: it is always pushed with its own
        // UpdateCityConnectionsAction (RunDeferredAction, BreakIceAreaAction, CaptureCityAction, ...).
        if (a.GetProperty("action_type").GetString() != "ScoutMoveAction")
        {
            var parsed = Actions.GameAction.FromJson(a);
            if (parsed is Actions.UpdateRoutesAction routes) routes.SkipConnections = true;
            return parsed;
        }
        WorldCoordinates C(JsonElement c) => new(c.GetProperty("x").GetInt32(), c.GetProperty("y").GetInt32());
        return new Forward.ScoutMoveForwardAction
        {
            PlayerId = a.GetProperty("PlayerId").GetInt32(), From = C(a.GetProperty("From")),
            Remaining = a.GetProperty("RemainingMoves").GetInt32(), Seed = (uint)a.GetProperty("seed").GetInt64(),
            Path = a.GetProperty("path").EnumerateArray().Select(C).ToList(),
        };
    }

    public static void ApplyHidden(GameState s, JsonElement h)
    {
        foreach (var p in h.GetProperty("players").EnumerateArray())
        {
            if (!s.Players.TryGetValue(p.GetProperty("id").GetInt32(), out var player)) continue;
            player.Tasks.Clear();
            foreach (var task in p.GetProperty("tasks").EnumerateArray())
                player.Tasks.Add(new(task.GetProperty("native_type").GetString()!, task.GetProperty("IsStarted").GetBoolean(), task.GetProperty("IsCompleted").GetBoolean(),
                    GetIntOrNull(task, "Kills") ?? GetIntOrNull(task, "Turns") ?? GetIntOrNull(task, "converts") ?? 0));
            player.Messages.Clear();
            foreach (var message in p.GetProperty("messages").EnumerateArray())
                player.Messages.Add(new(message.GetProperty("Type_Native").GetInt32(), message.GetProperty("Sender").GetInt32()));
        }
        // GameState.HasFlaggedNeedForUpdateRoutes (recorded since 19 October): set by an explore, cleared by RunDeferredAction.
        if (h.TryGetProperty("routes_flagged", out var flagged)) s.RoutesDirty = flagged.GetBoolean();
        s.PendingActions.Clear();
        if (h.TryGetProperty("pending_actions", out var pending))
            foreach (var action in pending.EnumerateArray()) s.PendingActions.Add(PendingAction(action));
        s.PendingTriggers.Clear();
        foreach (var trigger in h.GetProperty("pending_triggers").EnumerateArray())
        {
            var coordinates = trigger.GetProperty("coordinates");
            s.PendingTriggers.Add(new PendingTrigger(trigger.GetProperty("playerId").GetInt32(), trigger.GetProperty("opponentId").GetInt32(),
                trigger.GetProperty("type_Native").GetInt32(), new(coordinates.GetProperty("x").GetInt32(), coordinates.GetProperty("y").GetInt32())));
        }
        s.CurrentCommandIndex = h.GetProperty("current_command_index").GetInt32();
    }

    private static void ReadIntList(JsonElement e, string name, List<int> into)
    {
        if (e.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.Array)
            foreach (var x in v.EnumerateArray())
                into.Add(x.GetInt32());
    }

    private static int? GetIntOrNull(JsonElement e, string name) =>
        e.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.Number ? v.GetInt32() : null;

    private static WorldCoordinates? GetCoordsOrNull(JsonElement e, string name)
    {
        if (!e.TryGetProperty(name, out var v) || v.ValueKind != JsonValueKind.Object) return null;
        return new WorldCoordinates(v.GetProperty("x").GetInt32(), v.GetProperty("y").GetInt32());
    }
}
