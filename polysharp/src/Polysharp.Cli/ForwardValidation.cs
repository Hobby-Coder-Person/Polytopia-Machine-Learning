using System.Text.Json;
using Polysharp.Core.Commands;
using Polysharp.Core.Forward;
using Polysharp.Core.IO;
using Polysharp.Core.Parity;

static class ForwardValidation
{
    public static int Run(string path,string output,bool closedLoop=false,int checkpointEvery=0)
    {
        var data=GameLogicData.Load("gamedata/GameLogicData28.json");var simulator=new ForwardSimulator();
        var totals=new Dictionary<string,int>();var passes=new Dictionary<string,int>();var examples=new Dictionary<string,object>();
        var cases=0;var exact=0;
        var failures=new List<object>();
        Polysharp.Core.Model.GameState? previous=null;
        JsonElement priorExpected=default;
        var game=-1;var failedGames=new HashSet<int>();var skipped=0;
        foreach(var line in File.ReadLines(path))
        {
            using var doc=JsonDocument.Parse(line);var fixture=doc.RootElement;
            var command=GameCommand.FromJson(fixture.GetProperty("command"));var kind=command.Type;
            totals[kind]=totals.GetValueOrDefault(kind)+1;cases++;
            var currentGame=fixture.TryGetProperty("game",out var gameId)?gameId.GetInt32():0;
            var initial=fixture.TryGetProperty("before",out var before);
            if(!initial && closedLoop && failedGames.Contains(currentGame)) {skipped++;priorExpected=fixture.GetProperty("expected").Clone();continue;}
            var state=closedLoop && !initial && game==currentGame?previous!:
                TraceStateIO.LoadSnapshot(initial?before:priorExpected,data);
            game=currentGame;previous=state;priorExpected=fixture.GetProperty("expected").Clone();
            try
            {
                var actions=simulator.Execute(state,command);var expected=fixture.GetProperty("expected");
                if(checkpointEvery>0 && cases%checkpointEvery==0)
                {
                    var checkpoint=ForwardStateIO.Save(state);
                    state=ForwardStateIO.Load(checkpoint,data);previous=state;
                    if(ForwardStateIO.Save(state)!=checkpoint) throw new InvalidDataException("Checkpoint round trip changed simulator state");
                }
                var differences=new List<string>();
                foreach(var tile in expected.GetProperty("map_grid").EnumerateArray())
                {
                    differences.AddRange(Differ.CompareTile(state.Grid[tile.GetProperty("y").GetInt32()*state.Width+tile.GetProperty("x").GetInt32()],tile).Select(d=>d.ToString()));
                    if(tile.TryGetProperty("unit_details",out var unit) && unit.TryGetProperty("direction",out var direction) && state.UnitAt(new(tile.GetProperty("x").GetInt32(),tile.GetProperty("y").GetInt32())) is {} mine && mine.Direction!=direction.GetInt32())
                        differences.Add($"unit_direction @({mine.X},{mine.Y}): got {mine.Direction}, expected {direction}");
                }
                foreach(var player in expected.GetProperty("players").EnumerateArray())
                {
                    differences.AddRange(Differ.ComparePlayer(state.Players[player.GetProperty("id").GetInt32()],player).Select(d=>d.ToString()));
                    if(player.TryGetProperty("tasks",out var tasks))
                    {
                        var mine=state.Players[player.GetProperty("id").GetInt32()].Tasks;
                        foreach(var task in tasks.EnumerateArray())
                        {
                            var name=task.GetProperty("native_type").GetString();var own=mine.FirstOrDefault(t=>t.NativeType==name);
                            if(own==null || own.IsStarted!=task.GetProperty("IsStarted").GetBoolean() || own.IsCompleted!=task.GetProperty("IsCompleted").GetBoolean()
                                || task.TryGetProperty("Kills",out var kills) && own.Counter!=kills.GetInt32() || task.TryGetProperty("Turns",out var turns) && own.Counter!=turns.GetInt32()
                                || task.TryGetProperty("converts",out var converts) && own.Counter!=converts.GetInt32()) differences.Add($"player_task {player.GetProperty("id")}/{name}: got {own}, expected {task}");
                        }
                        if(mine.Count!=tasks.GetArrayLength()) differences.Add($"player_task_count {player.GetProperty("id")}: got {mine.Count}, expected {tasks.GetArrayLength()}");
                    }
                }
                foreach(var pair in new[] { ("turn",state.Turn),("active_player_id",state.ActivePlayerId),("current_unit_id",state.CurrentUnitId),("current_command_index",state.CurrentCommandIndex),("phase",state.Phase) })
                    if(expected.GetProperty(pair.Item1).GetInt32()!=pair.Item2) differences.Add($"{pair.Item1}: got {pair.Item2}, expected {expected.GetProperty(pair.Item1)}");
                if(expected.TryGetProperty("pending_triggers",out var triggers))
                {
                    var truth=triggers.EnumerateArray().Select(t=>new Polysharp.Core.Model.PendingTrigger(t.GetProperty("playerId").GetInt32(),t.GetProperty("opponentId").GetInt32(),t.GetProperty("type_Native").GetInt32(),new(t.GetProperty("coordinates").GetProperty("x").GetInt32(),t.GetProperty("coordinates").GetProperty("y").GetInt32()))).ToArray();
                    if(!state.PendingTriggers.SequenceEqual(truth)) differences.Add($"pending_triggers: got {JsonSerializer.Serialize(state.PendingTriggers)}, expected {JsonSerializer.Serialize(truth)}");
                }
                if(expected.TryGetProperty("pending_actions",out var pending))
                {
                    var truth=pending.EnumerateArray().Select(a=>a.GetProperty("action_type").GetString()).ToArray();
                    if(!state.PendingActions.Select(a=>a.TypeName).SequenceEqual(truth)) differences.Add($"pending_actions: got {JsonSerializer.Serialize(state.PendingActions.Select(a=>a.TypeName+(a is Polysharp.Core.Actions.ExploreAction e?$"@{e.Coordinates}":"")))}, expected {pending}");
                    else
                    {
                        var native=pending.EnumerateArray().Select(a=>Polysharp.Core.Actions.GameAction.FromJson(a)).ToArray();
                        var options=new JsonSerializerOptions {IncludeFields=true};
                        for(var i=0;i<native.Length;i++)
                            foreach(var field in native[i].GetType().GetFields(System.Reflection.BindingFlags.Public|System.Reflection.BindingFlags.Instance))
                            {
                                if(field.Name is "CommandType" or "CommandCoordinates" or "CommandOrigin" or "SkipConnections") continue;
                                var mineField=state.PendingActions[i].GetType().GetField(field.Name);
                                if(mineField!=null && JsonSerializer.Serialize(mineField.GetValue(state.PendingActions[i]),options)!=JsonSerializer.Serialize(field.GetValue(native[i]),options))
                                    differences.Add($"pending_action[{i}] {native[i].TypeName}.{field.Name}: got {JsonSerializer.Serialize(mineField.GetValue(state.PendingActions[i]),options)}, expected {JsonSerializer.Serialize(field.GetValue(native[i]),options)}");
                            }
                    }
                }
                if(differences.Count==0) { exact++;passes[kind]=passes.GetValueOrDefault(kind)+1; }
                else { failedGames.Add(game);var failure=new { @case=fixture.GetProperty("case").GetInt32(),game,kind,differences=differences.Take(20),generated=actions.Select(a=>a.TypeName),paths=actions.OfType<Polysharp.Core.Actions.MoveAction>().Select(a=>a.Path.Select(p=>new {x=p.X,y=p.Y})),scout_path=actions.OfType<ScoutMoveForwardAction>().Select(a=>new {x=a.From.X,y=a.From.Y}) };examples.TryAdd(kind,failure);failures.Add(failure); }
            }
            catch(Exception error) {failedGames.Add(game);var failure=new { @case=fixture.GetProperty("case").GetInt32(),game,kind,error=error.Message };examples.TryAdd(kind,failure);failures.Add(failure); }
        }
        var report=new { acceptance_passed=cases>0 && exact==cases,cases,exact,skipped,closed_loop=closedLoop,counts=totals,passes,examples,failures,
            checkpoint_every=checkpointEvery,scope="Independent command inputs only; all captured tile/player fields and command/turn/unit counters compared. Hidden fields require additional coverage." };
        var json=JsonSerializer.Serialize(report,new JsonSerializerOptions { WriteIndented=true });File.WriteAllText(output,json);
        Console.WriteLine(JsonSerializer.Serialize(new { report.acceptance_passed,cases,exact,passes,report.examples }));return exact==cases ? 0:2;
    }
}
