using System.Text.Json;
using Polysharp.Core.Actions;
using Polysharp.Core.Commands;
using Polysharp.Core.IO;
using Polysharp.Core.Model;

namespace Polysharp.Core.Parity;

/// <summary>
/// Replays an oracle trace through the engine, diffing after every action and
/// resyncing from ground truth, exactly like tools/diff_fuzzer.py — one
/// verdict per action, aggregated per action type.
/// </summary>
public sealed class TraceReplay
{
    private readonly string _tracePath;
    private readonly GameLogicData _data;

    public TraceReplay(string tracePath, GameLogicData data)
    {
        _tracePath = tracePath;
        _data = data;
    }

    /// <summary>When set, every diverged action is written here as one JSON line (seq, turn, type, action index, diffs).</summary>
    public TextWriter? DivergenceLog { get; set; }

    /// <summary>
    /// Also test the forward simulator: before each command (schema 2.2 and later, resync only), a copy of
    /// the resynced state, which is the engine's state before the command, runs the command through
    /// <see cref="Forward.ForwardSimulator"/> on its own. At the next command boundary the copy is compared
    /// with the engine's state after the command: every tile, unit and player, and the unit-id counter.
    /// Results go to <see cref="Report.Forward"/>; divergences are logged with type "Forward(&lt;command&gt;)".
    /// </summary>
    public bool ForwardCheck { get; set; }

    public sealed class TypeStats
    {
        public int Total;
        public int Ok;
        public int Diverged;
        public int UncheckedOnly;
        public int ExecErrors;
        public Dictionary<string, int> DiffKinds { get; } = new();
        public List<string> Examples { get; } = new();

        public void AddKind(string kind, string detail, bool storeExample)
        {
            DiffKinds[kind] = DiffKinds.GetValueOrDefault(kind) + 1;
            if (storeExample && Examples.Count < 3)
                Examples.Add($"{kind}: {detail}");
        }
    }

    public sealed class Report
    {
        public string Trace = "";
        public int Games;
        public int Actions;
        public int Ok;
        public int Diverged;
        public int UncheckedOnly;
        public int ExecErrors;
        public double ParityRate => Actions == 0 ? 0 : (double)Ok / Actions;
        /// <summary>Per game: the first diverging action (seq, type, first diff) and how many actions the game has.</summary>
        public Dictionary<int, string> FirstDivergence { get; } = new();
        public Dictionary<int, int> ActionsPerGame { get; } = new();
        public Dictionary<string, TypeStats> ByType { get; } = new();
        /// <summary>Forward-simulator verdicts per command type (only with <see cref="ForwardCheck"/>).</summary>
        public Dictionary<string, TypeStats> Forward { get; } = new();
        public int ForwardCommands;
        public int ForwardOk;
        public int ForwardDiverged;
        public int ForwardErrors;
    }

    /// <summary>A forward-simulated copy waiting for the engine's result of its command.</summary>
    private sealed record PendingForward(GameState Copy, string Command, int Seq, int Turn, string? Error, string[] Generated)
    {
        /// <summary>The engine's recorded actions of the command (no-ops are not in the trace).</summary>
        public List<string> Engine { get; } = new();
    }

    private static readonly JsonSerializerOptions FieldOptions = new() { IncludeFields = true };

    /// <summary>Field-by-field differences of two objects of the same type, as "name: mine → truth".</summary>
    private static IEnumerable<string> FieldDiffs(object? mine, object? truth, string prefix)
    {
        if (mine == null || truth == null)
        {
            if ((mine == null) != (truth == null)) yield return $"{prefix}: mine={(mine == null ? "none" : "present")} truth={(truth == null ? "none" : "present")}";
            yield break;
        }
        var a = JsonSerializer.SerializeToElement(mine, FieldOptions);
        var b = JsonSerializer.SerializeToElement(truth, FieldOptions);
        foreach (var property in b.EnumerateObject())
        {
            if (property.Name is "DirectionKnown" or "Passenger") continue;
            if (!a.TryGetProperty(property.Name, out var value) || value.GetRawText() != property.Value.GetRawText())
                yield return $"{prefix}.{property.Name}: mine={(a.TryGetProperty(property.Name, out var v) ? v.GetRawText() : "-")} truth={property.Value.GetRawText()}";
        }
    }

    /// <summary>An action as "Type {fields}" (the fields Core models), for forward-divergence logs.</summary>
    private static string Describe(GameAction a)
    {
        var fields = JsonSerializer.SerializeToElement(a, a.GetType(), FieldOptions).EnumerateObject()
            .Where(f => f.Name is not ("TypeName" or "CommandType" or "CommandCoordinates" or "CommandOrigin" or "PlayerId")
                && f.Value.ValueKind != JsonValueKind.Null)
            .Select(f => $"{f.Name}={f.Value.GetRawText()}");
        return $"{a.TypeName} p{a.PlayerId} {string.Join(" ", fields)}".TrimEnd();
    }

    private static string Relations(PlayerState p) => JsonSerializer.Serialize(
        p.Relations.Where(r => r.Key != p.Id && r.Value != new DiplomacyRelation()).OrderBy(r => r.Key).ToDictionary(r => r.Key, r => r.Value), FieldOptions);

    private void SettleForward(Report report, PendingForward? pending, GameState truthAfter, int game)
    {
        if (pending == null) return;
        var stats = report.Forward.TryGetValue(pending.Command, out var st) ? st : report.Forward[pending.Command] = new TypeStats();
        report.ForwardCommands++;
        stats.Total++;
        var diffs = new List<string>();
        if (pending.Error != null)
        {
            report.ForwardErrors++;
            stats.ExecErrors++;
            stats.AddKind("exec_error", $"g{game} s{pending.Seq} {pending.Error}", true);
            diffs.Add($"exec_error: {pending.Error}");
        }
        else
        {
            var mine = pending.Copy;
            for (var i = 0; i < mine.Grid.Length; i++)
            {
                var field = Differ.FirstTileDifference(mine.Grid[i], truthAfter.Grid[i], truthAfter.FogKnown);
                if (field == null) continue;
                var at = $"({mine.Grid[i].X},{mine.Grid[i].Y})";
                var detail = field switch
                {
                    "improvement" => FieldDiffs(mine.Grid[i].Improvement, truthAfter.Grid[i].Improvement, "improvement").ToList(),
                    "unit" or "unit_direction" => FieldDiffs(mine.Grid[i].Unit, truthAfter.Grid[i].Unit, "unit").ToList(),
                    _ => new List<string>(),
                };
                if (detail.Count == 0) diffs.Add($"tile_{field}: {at}");
                else diffs.AddRange(detail.Select(d => $"tile_{d.Split(':')[0]}: {at} {d[(d.IndexOf(':') + 2)..]}"));
            }
            foreach (var (id, truthPlayer) in truthAfter.Players)
            {
                if (!mine.Players.TryGetValue(id, out var minePlayer)) { diffs.Add($"player_missing: {id}"); continue; }
                foreach (var d in FieldDiffs(minePlayer, truthPlayer, "player"))
                    if (!d.StartsWith("player.Relations") && !d.StartsWith("player.RelationsKnown"))
                        diffs.Add($"{d.Split(':')[0]}: [{id}] {d[(d.IndexOf(':') + 2)..]}");
                if (Relations(minePlayer) != Relations(truthPlayer))
                    diffs.Add($"player.Relations: [{id}] mine={Relations(minePlayer)} truth={Relations(truthPlayer)}");
            }
            if (!mine.PendingActions.Select(x => x.TypeName).SequenceEqual(truthAfter.PendingActions.Select(x => x.TypeName)))
                diffs.Add($"pending_actions: mine={string.Join(",", mine.PendingActions.Select(x => x.TypeName))} truth={string.Join(",", truthAfter.PendingActions.Select(x => x.TypeName))}");
            if (!mine.PendingTriggers.SequenceEqual(truthAfter.PendingTriggers))
                diffs.Add($"pending_triggers: mine={JsonSerializer.Serialize(mine.PendingTriggers)} truth={JsonSerializer.Serialize(truthAfter.PendingTriggers)}");
            if (truthAfter.CurrentUnitIdKnown && mine.CurrentUnitId != truthAfter.CurrentUnitId)
                diffs.Add($"current_unit_id: mine={mine.CurrentUnitId} truth={truthAfter.CurrentUnitId}");
            if (mine.Turn != truthAfter.Turn) diffs.Add($"turn: mine={mine.Turn} truth={truthAfter.Turn}");
            if (mine.ActivePlayerId != truthAfter.ActivePlayerId) diffs.Add($"active_player: mine={mine.ActivePlayerId} truth={truthAfter.ActivePlayerId}");
            if (diffs.Count == 0) { report.ForwardOk++; stats.Ok++; return; }
            report.ForwardDiverged++;
            stats.Diverged++;
            foreach (var d in diffs) stats.AddKind(d.Split(':')[0], $"g{game} s{pending.Seq} {d}", stats.Diverged <= 3);
        }
        DivergenceLog?.WriteLine(JsonSerializer.Serialize(new
        {
            game, seq = pending.Seq, turn = pending.Turn, type = $"Forward({pending.Command})", action_index = -1,
            diffs = diffs.Take(40).ToArray(), generated = pending.Generated, engine = pending.Engine,
        }));
    }

    /// <param name="resync">Restore ground truth after every action (per-action verdicts).
    /// False runs closed-loop: drift accumulates, measuring end-to-end determinism.</param>
    public Report Run(bool resync = true, HashSet<int>? onlyGames = null, Action<string>? log = null)
    {
        var report = new Report { Trace = _tracePath };

        GameState? state = null;
        // The engine's full world, maintained from init + every delta. Tiles
        // outside an action's delta must be unchanged; the mirror lets the
        // replay check that and resync them too.
        GameState? truth = null;
        var game = -1;
        var schema = 1.0;
        // Command boundary tracking: a command's own effects (CommandBase.Execute)
        // run once, before its first action. Schema 2.2 records them as a
        // "CommandExecute" pseudo-action; older traces fold them into the first
        // recorded action, so the replay applies them silently there.
        string? lastCommand = null;
        var lastActionIndex = int.MaxValue;
        PendingForward? pendingForward = null;
        JsonElement? pendingCommand = null;
        var simulator = new Forward.ForwardSimulator();

        // The resynced state is the engine's state before the command: settle the previous command's forward copy
        // against it, then run this command through the forward simulator on a fresh copy.
        void StartForward(int turn)
        {
            SettleForward(report, pendingForward, state!, game);
            var command = pendingCommand!.Value;
            var copy = state!.Clone();
            string? error = null;
            var generated = Array.Empty<string>();
            try { generated = simulator.Execute(copy, GameCommand.FromJson(command)).Select(Describe).ToArray(); }
            catch (Exception ex) { error = ex.Message; }
            pendingForward = new PendingForward(copy, command.GetProperty("action_type").GetString()!, state.Sequence + 1, turn, error, generated);
        }

        foreach (var rawLine in File.ReadLines(_tracePath))
        {
            if (string.IsNullOrWhiteSpace(rawLine)) continue;
            var line = JsonDocument.Parse(rawLine);
            using var _ = line;
            var root = line.RootElement;
            if (!root.TryGetProperty("kind", out var kindEl))
                throw new InvalidDataException(
                    $"{_tracePath} is not an oracle trace (no 'kind' field); replay needs tools/oracle_trace.py output with an init snapshot");
            var kind = kindEl.GetString();

            switch (kind)
            {
                case "header":
                    report.Games = root.GetProperty("games").GetInt32();
                    schema = root.TryGetProperty("schema", out var schemaEl) ? schemaEl.GetDouble() : 1.0;
                    // The recording build: 2.18 pushes HoudiniAction on an occupied spawn; older traces carry no build.
                    simulator.HoudiniOnOccupiedSpawn = root.TryGetProperty("build", out var buildEl)
                        && Version.TryParse(buildEl.GetString(), out var build) && build >= new Version(2, 18);
                    break;

                case "init":
                {
                    if (state != null) SettleForward(report, pendingForward, state, game);
                    pendingForward = null;
                    game = root.GetProperty("game").GetInt32();
                    if (onlyGames == null || onlyGames.Contains(game))
                    {
                        state = TraceStateIO.LoadSnapshot(root.GetProperty("snapshot"), _data);
                        truth = TraceStateIO.LoadSnapshot(root.GetProperty("snapshot"), _data);
                    }
                    lastCommand = null;
                    lastActionIndex = int.MaxValue;
                    break;
                }

                case "command":
                    // Schema 2.4: every issued command, before its actions. Without hidden records (2.4) the forward
                    // check starts here; with them (2.5) it waits for the hidden record that follows.
                    if (state != null && game == root.GetProperty("game").GetInt32())
                    {
                        pendingCommand = root.GetProperty("command").Clone();
                        if (ForwardCheck && resync && schema < 2.5) StartForward(root.GetProperty("turn").GetInt32());
                    }
                    break;

                case "hidden":
                    // Schema 2.5: the engine's tasks, messages, triggers and command counter before the next command.
                    if (state != null && game == root.GetProperty("game").GetInt32())
                    {
                        TraceStateIO.ApplyHidden(state, root);
                        TraceStateIO.ApplyHidden(truth!, root);
                        if (root.TryGetProperty("final", out var final) && final.GetBoolean())
                            SettleForward(report, pendingForward, state, game);       // the last command of the game
                        else if (ForwardCheck && resync && pendingCommand is { } c) StartForward(state.Turn);
                        if (root.TryGetProperty("final", out var finalFlag) && finalFlag.GetBoolean()) pendingForward = null;
                    }
                    break;

                case "action":
                {
                    if (game != root.GetProperty("game").GetInt32() || state == null)
                        break;
                    if (onlyGames != null && !onlyGames.Contains(game))
                        break;

                    var actionEl = root.GetProperty("action_taken");
                    var typeName = actionEl.GetProperty("action_type").GetString()!;
                    var hasCommand = root.TryGetProperty("command", out var cmdEl) && cmdEl.ValueKind == JsonValueKind.Object;
                    var commandRaw = hasCommand ? cmdEl.GetRawText() : "";
                    var actionIndex = root.TryGetProperty("action_index", out var ai) ? ai.GetInt32() : 0;
                    var isCommandExecute = typeName == "CommandExecute";
                    var newCommand = isCommandExecute || actionIndex <= lastActionIndex || commandRaw != lastCommand;
                    lastCommand = commandRaw;
                    lastActionIndex = actionIndex;
                    if (isCommandExecute && hasCommand)
                        typeName = $"CommandExecute({cmdEl.GetProperty("action_type").GetString()})";
                    var stats = report.ByType.TryGetValue(typeName, out var st)
                        ? st
                        : report.ByType[typeName] = new TypeStats();

                    report.Actions++;
                    stats.Total++;
                    report.ActionsPerGame[game] = report.ActionsPerGame.GetValueOrDefault(game) + 1;

                    List<Differ.Diff> diffs;
                    var executionFailed = false;
                    try
                    {
                        // In schema 2.2, observable command mutations have their
                        // own record. An absent record means there was no delta;
                        // older schemas fold those mutations into the first action.
                        if (newCommand && hasCommand && (isCommandExecute || schema < 2.2))
                            CommandExecutor.Execute(state, GameCommand.FromJson(cmdEl));
                        if (isCommandExecute)
                            state.Sequence++;
                        else
                            ActionExecutor.Simulate(state, GameAction.FromJson(actionEl, hasCommand ? cmdEl : null));
                        diffs = CollectDiffs(state, root);
                        diffs.AddRange(CollectUntouchedDiffs(state, truth!, root));
                    }
                    catch (Exception ex)
                    {
                        executionFailed = true;
                        report.ExecErrors++;
                        stats.ExecErrors++;
                        stats.AddKind("exec_error", $"g{game} s{root.GetProperty("seq").GetInt32()} {ex.Message}", true);
                        report.FirstDivergence.TryAdd(game,
                            $"action {report.ActionsPerGame[game]} (seq {root.GetProperty("seq").GetInt32()}, {typeName}): execution error: {ex.Message}");
                        diffs = new List<Differ.Diff>();
                    }

                    var checkedDiffs = new List<Differ.Diff>();
                    var uncheckedDiffs = new List<Differ.Diff>();
                    foreach (var d in diffs)
                    {
                        // One oracle artifact is not derivable from the action
                        // record: turn/active on non-EndTurn actions when the
                        // recorder dropped a no-op nature EndTurn between the
                        // recorded ones (fixed in the oracle as of schema v2.1).
                        var isUnchecked =
                            schema < 2.1 && typeName != "EndTurnAction" && (d.Kind == "turn" || d.Kind == "active_player");
                        (isUnchecked ? uncheckedDiffs : checkedDiffs).Add(d);
                    }

                    if (checkedDiffs.Count > 0 && !report.FirstDivergence.ContainsKey(game))
                        report.FirstDivergence[game] =
                            $"action {report.ActionsPerGame[game]} (seq {root.GetProperty("seq").GetInt32()}, {typeName}): {checkedDiffs[0]}";
                    if (checkedDiffs.Count > 0)
                    {
                        DivergenceLog?.WriteLine(JsonSerializer.Serialize(new
                        {
                            game, seq = root.GetProperty("seq").GetInt32(), turn = root.GetProperty("turn").GetInt32(),
                            type = typeName, action_index = actionIndex, diffs = checkedDiffs.Select(d => $"{d.Kind}: {d.Detail}").ToArray()
                        }));
                        report.Diverged++;
                        stats.Diverged++;
                        foreach (var d in checkedDiffs)
                            stats.AddKind(d.Kind, $"g{game} s{root.GetProperty("seq").GetInt32()} {d.Detail}", stats.Diverged <= 3);
                    }
                    else if (uncheckedDiffs.Count > 0)
                    {
                        report.UncheckedOnly++;
                        stats.UncheckedOnly++;
                        foreach (var d in uncheckedDiffs)
                            stats.AddKind("unchecked_" + d.Kind, d.Detail, false);
                    }
                    else if (!executionFailed)
                    {
                        report.Ok++;
                        stats.Ok++;
                    }

                    if (!isCommandExecute) pendingForward?.Engine.Add(Describe(GameAction.FromJson(actionEl)));
                    ApplyToMirror(truth!, root);
                    if (resync) Resync(state, truth!, root);
                    break;
                }
            }
        }

        if (state != null) SettleForward(report, pendingForward, state, game);
        return report;
    }

    private static List<Differ.Diff> CollectDiffs(GameState state, JsonElement actionLine)
    {
        var diffs = new List<Differ.Diff>();

        if (state.Turn != actionLine.GetProperty("turn").GetInt32())
            diffs.Add(new Differ.Diff("turn", $"turn: mine={state.Turn} truth={actionLine.GetProperty("turn").GetInt32()}"));
        if (state.ActivePlayerId != actionLine.GetProperty("active_player_id").GetInt32())
            diffs.Add(new Differ.Diff("active_player", $"active: mine={state.ActivePlayerId} truth={actionLine.GetProperty("active_player_id").GetInt32()}"));
        if (state.Sequence != actionLine.GetProperty("seq").GetInt32())
            diffs.Add(new Differ.Diff("sequence", $"seq: mine={state.Sequence} truth={actionLine.GetProperty("seq").GetInt32()}"));
        if (actionLine.TryGetProperty("current_unit_id", out var cuid) && state.CurrentUnitId != cuid.GetInt32())
            diffs.Add(new Differ.Diff("current_unit_id", $"current_unit_id: mine={state.CurrentUnitId} truth={cuid.GetInt32()}"));

        foreach (var t in actionLine.GetProperty("map_delta").EnumerateArray())
        {
            var coord = new WorldCoordinates(t.GetProperty("x").GetInt32(), t.GetProperty("y").GetInt32());
            diffs.AddRange(Differ.CompareTile(state.Tile(coord), t));
        }

        foreach (var p in actionLine.GetProperty("players").EnumerateArray())
        {
            var id = p.GetProperty("id").GetInt32();
            if (state.GetPlayer(id) is { } mine)
                diffs.AddRange(Differ.ComparePlayer(mine, p));
        }

        return diffs;
    }

    private static HashSet<int> DeltaIndices(GameState s, JsonElement actionLine)
    {
        var set = new HashSet<int>();
        foreach (var t in actionLine.GetProperty("map_delta").EnumerateArray())
            set.Add(t.GetProperty("y").GetInt32() * s.Width + t.GetProperty("x").GetInt32());
        return set;
    }

    /// <summary>Tiles the engine left alone must be unchanged by the executor too.</summary>
    private static IEnumerable<Differ.Diff> CollectUntouchedDiffs(GameState state, GameState truth, JsonElement actionLine)
    {
        var delta = DeltaIndices(state, actionLine);
        for (var i = 0; i < state.Grid.Length; i++)
        {
            if (delta.Contains(i)) continue;
            if (Differ.FirstTileDifference(state.Grid[i], truth.Grid[i], truth.FogKnown) is { } field)
                yield return new Differ.Diff("untouched_" + field,
                    $"tile ({state.Grid[i].X},{state.Grid[i].Y}) outside the engine's delta changed: {field}");
        }
    }

    private static void ApplyToMirror(GameState truth, JsonElement actionLine)
    {
        foreach (var t in actionLine.GetProperty("map_delta").EnumerateArray())
            TraceStateIO.ApplyTileRecord(truth, t);
        foreach (var p in actionLine.GetProperty("players").EnumerateArray())
            TraceStateIO.ApplyPlayerRecord(truth, p);
    }

    private static void Resync(GameState state, GameState truth, JsonElement actionLine)
    {
        // Facing is unrecorded in most traces: units the truth leaves without one keep Core's.
        var facings = new Dictionary<int, int>();
        foreach (var u in state.AllUnits())
            foreach (var unit in u.Passenger is { } p ? new[] { u, p } : new[] { u })
                if (unit.DirectionKnown) facings[unit.Id] = unit.Direction;
        // Tiles outside the delta: restore from the mirror if the executor
        // touched them (keeping any modelled passenger a v1 mirror lacks).
        var delta = DeltaIndices(state, actionLine);
        for (var i = 0; i < state.Grid.Length; i++)
        {
            if (delta.Contains(i)) continue;
            if (Differ.FirstTileDifference(state.Grid[i], truth.Grid[i], truth.FogKnown) is null) continue;
            var passenger = state.Grid[i].Unit?.Passenger;
            state.Grid[i] = truth.Grid[i].Clone();
            if (!truth.FogKnown && passenger != null && state.Grid[i].Unit is { Passenger: null } u)
                u.Passenger = passenger;
        }

        foreach (var t in actionLine.GetProperty("map_delta").EnumerateArray())
        {
            var tile = state.Tile(new WorldCoordinates(t.GetProperty("x").GetInt32(), t.GetProperty("y").GetInt32()));
            var modelledPassenger = tile.Unit?.Passenger;
            TraceStateIO.ApplyTileRecord(state, t);
            // v1 records do not carry passengers: keep the modelled one when the
            // truth still shows a carrier on this tile.
            if (modelledPassenger != null && tile.Unit is { Passenger: null } carrier
                && t.TryGetProperty("unit_details", out var ud) && !ud.TryGetProperty("passenger", out _)
                && state.Data?.UnitCanCarry(carrier.Type) == true)
                carrier.Passenger = modelledPassenger;
        }
        foreach (var p in actionLine.GetProperty("players").EnumerateArray())
            TraceStateIO.ApplyPlayerRecord(state, p);
        foreach (var u in state.AllUnits())
            foreach (var unit in u.Passenger is { } p ? new[] { u, p } : new[] { u })
                if (!unit.DirectionKnown && facings.TryGetValue(unit.Id, out var facing))
                {
                    unit.Direction = facing;
                    unit.DirectionKnown = true;
                }
        state.Turn = actionLine.GetProperty("turn").GetInt32();
        state.ActivePlayerId = actionLine.GetProperty("active_player_id").GetInt32();
        state.Sequence = actionLine.GetProperty("seq").GetInt32();

        if (actionLine.TryGetProperty("current_unit_id", out var cuid))
        {
            state.CurrentUnitId = cuid.GetInt32();
            state.CurrentUnitIdKnown = true;
        }
        else
        {
            // v1 traces do not record CurrentUnitId and drop the no-op actions
            // that consume ids; adopt the highest id the truth shows so unit-id
            // estimation errors do not cascade across the rest of a game.
            foreach (var u in state.AllUnits()) state.CurrentUnitId = Math.Max(state.CurrentUnitId, u.Id);
        }
    }
}
