using System.Buffers.Binary;
using System.Runtime.InteropServices;
using System.Text.Json;
using Polysharp.Native;

/// <summary>
/// JSON-lines requests; batches share one runtime and cross the process boundary once.
/// Protocol 1 answers with JSON lines (tensors as base64). Protocol 2 (<c>--binary</c>) answers with frames:
/// int32 header length, int32 payload length, the UTF-8 JSON header, then the payload: raw little-endian
/// tensors that the header references as [offset, length] byte ranges.
/// </summary>
static class NativeServer
{
    static readonly JsonSerializerOptions Json=new() { PropertyNamingPolicy=JsonNamingPolicy.SnakeCaseLower,PropertyNameCaseInsensitive=true };
    static int Int(JsonElement e,string key,int fallback) => e.TryGetProperty(key,out var v) && v.ValueKind!=JsonValueKind.Null ? v.GetInt32():fallback;
    static bool Bool(JsonElement e,string key,bool fallback=false) => e.TryGetProperty(key,out var v) && v.ValueKind!=JsonValueKind.Null ? v.GetBoolean():fallback;
    public static MatchSettings Settings(JsonElement e,int? seed=null) => new(seed ?? Int(e,"seed",1234),Int(e,"size",11),Int(e,"map_preset",3),Int(e,"mode",1),
        Int(e,"difficulty",1),e.TryGetProperty("tribes",out var tribes) ? tribes.EnumerateArray().Select(v=>v.GetInt32()).ToArray():null,
        Int(e,"human_players",1),e.TryGetProperty("turn_limit",out var turns) && turns.ValueKind!=JsonValueKind.Null ? turns.GetInt32():null,
        e.TryGetProperty("score_limit",out var score) && score.ValueKind!=JsonValueKind.Null ? score.GetInt32():null);

    sealed class Episode(NativeEnvironment environment,JsonElement settings) : IDisposable
    {
        public NativeEnvironment Environment { get; } = environment;
        public JsonElement Settings { get; } = settings.Clone();
        public void Dispose() => Environment.Dispose();
    }

    /// <summary>Raw tensors of one binary response.</summary>
    sealed class Payload
    {
        readonly MemoryStream stream=new();
        public int[] Add<T>(ReadOnlySpan<T> values) where T : unmanaged
        {
            // 8-byte alignment keeps NumPy views aligned.
            while(stream.Length%8!=0) stream.WriteByte(0);
            var offset=(int)stream.Length;var bytes=MemoryMarshal.AsBytes(values);stream.Write(bytes);
            return [offset,bytes.Length];
        }
        public int Length => (int)stream.Length;
        public void CopyTo(Stream output) { stream.Position=0;stream.CopyTo(output); }
    }

    static object Encode(EnvironmentResult r,Payload? payload,bool names)
    {
        var o=r.Observation;
        if(payload is null)
            return new { observation=new { o.Width,o.Height,o.Channels,planes=Convert.ToBase64String(MemoryMarshal.AsBytes(o.Planes.AsSpan())),
                dtype="float32-le",layout="channel,y,x",o.Scalars,o.Empire },r.Reward,r.Terminated,r.Truncated,r.Agent,r.Turn,r.Phase,r.Winner,
                r.ActionNames,actions=r.Actions?.Select(Convert.ToBase64String).ToArray(),r.Scores,
                action_features=Convert.ToBase64String(MemoryMarshal.AsBytes(r.ActionFeatures.AsSpan())),r.Rewards };
        return new { observation=new { o.Width,o.Height,planes=payload.Add<float>(o.Planes),empire=payload.Add<float>(o.Empire),o.Scalars },r.Reward,r.Terminated,r.Truncated,
            r.Agent,r.Turn,r.Phase,r.Winner,action_count=r.ActionCount,action_names=names ? r.ActionNames:null,
            action_features=payload.Add<int>(r.ActionFeatures),actions=r.Actions?.Select(Convert.ToBase64String).ToArray(),r.Scores,r.Rewards,
            expert_action=r.ExpertAction==-1 ? (int?)null:r.ExpertAction,expert_missing=r.ExpertMissing };
    }

    public static int Run(bool binary=false)
    {
        using var engine=new NativeEngine();var episodes=new Dictionary<int,Episode>();
        Payload? payload=null;
        Episode Create(JsonElement request)
        {
            byte[]? agents=request.TryGetProperty("agents",out var list) && list.ValueKind==JsonValueKind.Array
                ? list.EnumerateArray().Select(v=>checked((byte)v.GetInt32())).ToArray():null;
            // Protocol 2 defaults to the fog-respecting action list and omits command bytes (op "commands" fetches them).
            var environment=new NativeEnvironment(engine,checked((byte)Int(request,"agent",1)),Int(request,"max_turns",1000),Bool(request,"omniscient"),
                agents,Bool(request,"explored_actions_only",binary)) { IncludeCommandBytes=Bool(request,"command_bytes",!binary),ExpertLabels=Bool(request,"expert") };
            return new(environment,request);
        }
        object Dispatch(JsonElement request)
        {
            var op=request.GetProperty("op").GetString();var id=Int(request,"env",0);
            if(op=="hello") return new { backend="native-csharp",engine.GameVersion,engine.DataVersion,protocol=binary ? 2:1,
                channels=NativeMatch.ObservationChannels,action_kinds=LegalActionSet.Kinds,action_feature_columns=LegalActionSet.FeatureColumns };
            if(op=="batch") return request.GetProperty("requests").EnumerateArray().Select(Dispatch).ToArray();
            if(op=="reset")
            {
                var episode=Create(request);
                try
                {
                    var result=episode.Environment.Reset(Settings(request));
                    if(episodes.Remove(id,out var old)) old.Dispose();
                    episodes[id]=episode;return Encode(result,payload,Bool(request,"action_names",true));
                }
                catch { episode.Dispose();throw; }
            }
            if(op=="close") { if(episodes.Remove(id,out var old)) old.Dispose();return new { closed=id }; }
            if(!episodes.TryGetValue(id,out var current)) throw new ArgumentException("Unknown environment; call reset first");
            var env=current.Environment;var names=Bool(current.Settings,"action_names",true);
            switch(op)
            {
                case "step":
                {
                    var result=request.TryGetProperty("command",out var c) ? env.Step(Convert.FromBase64String(c.GetString()!)):env.Step(request.GetProperty("action").GetInt32());
                    // Auto-reset keeps vectorized collection to one exchange per step.
                    if((result.Terminated || result.Truncated) && request.TryGetProperty("reset_seed",out var seed) && seed.ValueKind==JsonValueKind.Number)
                    {
                        var final=Encode(result,payload,names);
                        return new { final,reset=Encode(env.Reset(Settings(current.Settings,seed.GetInt32())),payload,names) };
                    }
                    return Encode(result,payload,names);
                }
                case "expert_step":
                {
                    // The built-in AI plays the acting controlled player's move (its command need not be in the legal list).
                    var result=env.StepExpert();
                    if((result.Terminated || result.Truncated) && request.TryGetProperty("reset_seed",out var seed) && seed.ValueKind==JsonValueKind.Number)
                        return new { final=Encode(result,payload,names),reset=Encode(env.Reset(Settings(current.Settings,seed.GetInt32())),payload,names) };
                    return Encode(result,payload,names);
                }
                case "observe": return Encode(env.Result(),payload,names);
                case "commands": return new { actions=env.LegalActions().AllBytes().Select(Convert.ToBase64String).ToArray() };
                case "timings":
                {
                    var t=env.Timings;
                    return new { ai_seconds=t.Ai.TotalSeconds,execute_seconds=t.Execute.TotalSeconds,legal_seconds=t.Legal.TotalSeconds,
                        observe_seconds=t.Observe.TotalSeconds,ai_commands=t.AiCommands,agent_commands=t.AgentCommands };
                }
                case "save": return new { state=Convert.ToBase64String(env.Save()) };
                case "load": return Encode(env.Load(Convert.FromBase64String(request.GetProperty("state").GetString()!)),payload,names);
                default: throw new ArgumentException($"Unknown operation: {op}");
            }
        }
        var output=Console.OpenStandardOutput();
        void Respond(object response)
        {
            if(!binary) { Console.WriteLine(JsonSerializer.Serialize(response,Json));return; }
            var header=JsonSerializer.SerializeToUtf8Bytes(response,Json);
            Span<byte> lengths=stackalloc byte[8];
            BinaryPrimitives.WriteInt32LittleEndian(lengths,header.Length);BinaryPrimitives.WriteInt32LittleEndian(lengths[4..],payload!.Length);
            output.Write(lengths);output.Write(header);payload.CopyTo(output);output.Flush();
        }
        try
        {
            string? line;
            while((line=Console.ReadLine()) is not null)
            {
                payload=binary ? new():null;
                try
                {
                    using var document=JsonDocument.Parse(line);
                    Respond(new { ok=true,result=Dispatch(document.RootElement) });
                }
                catch(Exception error) { payload=binary ? new():null;Respond(new { ok=false,error=error.Message }); }
            }
        }
        finally { foreach(var episode in episodes.Values) episode.Dispose(); }
        return 0;
    }
}
