using System.Text.Json;
using Polysharp.Core.Commands;
using Polysharp.Core.Forward;
using Polysharp.Core.IO;
using Polysharp.Core.Model;

/// <summary>Independent C# forward model. Commands must come from a legal policy or oracle.</summary>
static class ForwardServer
{
    static readonly JsonSerializerOptions Json=new() {PropertyNamingPolicy=JsonNamingPolicy.SnakeCaseLower};
    static int Int(JsonElement e,string key,int fallback)=>e.TryGetProperty(key,out var value)?value.GetInt32():fallback;
    static object Summary(GameState state)=>new {state.Turn,state.ActivePlayerId,state.Phase,state.CurrentCommandIndex,state.CurrentUnitId,
        terminated=state.Phase is 3 or 4,pending_triggers=state.PendingTriggers,
        players=state.Players.Values.Select(p=>new {p.Id,p.Stars,p.Score,p.Cities,p.Kills,p.Casualties})};
    public static int Run(string dataPath)
    {
        var data=GameLogicData.Load(dataPath);var simulator=new ForwardSimulator();var states=new Dictionary<int,GameState>();
        object Dispatch(JsonElement request)
        {
            var op=request.GetProperty("op").GetString();var id=Int(request,"env",0);
            if(op=="hello") return new {backend="independent-csharp",rules_version=Polysharp.Core.Model.GameState.SupportedRulesVersions.Max(),data_version=28,protocol=1,
                command_validation="requires legal commands",checkpoint_format="polysharp-forward-v1"};
            if(op=="batch") return request.GetProperty("requests").EnumerateArray().Select(Dispatch).ToArray();
            if(op=="reset")
            {
                var state=TraceStateIO.LoadSnapshot(request.GetProperty("snapshot"),data);
                if(!Polysharp.Core.Model.GameState.SupportedRulesVersions.Contains(state.RulesVersion)) throw new ArgumentException("Unsupported snapshot rules version");
                states[id]=state;return Summary(state);
            }
            if(op=="load") {var state=ForwardStateIO.Load(request.GetProperty("state").GetString()!,data);states[id]=state;return Summary(state);}
            if(op=="close") {states.Remove(id);return new {closed=id};}
            if(!states.TryGetValue(id,out var current)) throw new ArgumentException("Unknown environment; reset with an original-engine snapshot or load a checkpoint");
            if(op=="clone") {var destination=request.GetProperty("to").GetInt32();states[destination]=current.Clone();return Summary(states[destination]);}
            if(op=="save" || op=="observe") return new {summary=Summary(current),state=ForwardStateIO.Save(current)};
            if(op=="step")
            {
                // Commit only a completed transition. Errors leave this environment intact.
                var next=current.Clone();var actions=simulator.Execute(next,GameCommand.FromJson(request.GetProperty("command")));
                states[id]=next;
                return new {summary=Summary(next),actions=actions.Select(a=>a.TypeName)};
            }
            throw new ArgumentException($"Unknown operation: {op}");
        }
        string? line;
        while((line=Console.ReadLine()) is not null)
        {
            try {using var document=JsonDocument.Parse(line);var result=Dispatch(document.RootElement);Console.WriteLine(JsonSerializer.Serialize(new {ok=true,result},Json));}
            catch(Exception error) {Console.WriteLine(JsonSerializer.Serialize(new {ok=false,error=error.Message},Json));}
        }
        return 0;
    }
}
