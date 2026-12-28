using System.Diagnostics;
using System.Text.Json;
using Polysharp.Core.Commands;
using Polysharp.Core.Forward;
using Polysharp.Core.IO;
using Polysharp.Core.Model;
using Polysharp.Native;

static class ForwardBenchmarks
{
    sealed record Fixture(GameState State,GameCommand Command,byte[] NativeState,byte[] NativeCommand);
    public static int Run(string output)
    {
        var data=GameLogicData.Load("gamedata/GameLogicData28.json");
        var fixtures=new List<Fixture>();
        using var originals=File.ReadLines("polysharp/tests/fixtures/native_commands.jsonl").GetEnumerator();
        foreach(var line in File.ReadLines("polysharp/tests/fixtures/forward_commands.jsonl"))
        {
            if(!originals.MoveNext()) throw new InvalidDataException("Missing paired native fixture");
            using var core=JsonDocument.Parse(line);using var native=JsonDocument.Parse(originals.Current);
            var c=core.RootElement;var n=native.RootElement;
            var command=GameCommand.FromJson(c.GetProperty("command"));
            if(command.Type!=n.GetProperty("kind").GetString()) throw new InvalidDataException("Paired command types differ");
            fixtures.Add(new(TraceStateIO.LoadSnapshot(c.GetProperty("before"),data),command,
                Convert.FromBase64String(n.GetProperty("before").GetString()!),
                Convert.FromBase64String(n.GetProperty("command").GetString()!)));
        }
        if(originals.MoveNext()) throw new InvalidDataException("Extra native fixture");
        var simulator=new ForwardSimulator();using var engine=new NativeEngine();
        var runs=new List<object>();
        // First round warms JIT and native method caches and is discarded.
        for(var round=0;round<4;round++)
        {
            long coreTicks=0,nativeTicks=0,cloneTicks=0;
            foreach(var f in fixtures)
            {
                var start=Stopwatch.GetTimestamp();var state=f.State.Clone();
                cloneTicks+=Stopwatch.GetTimestamp()-start;
                start=Stopwatch.GetTimestamp();simulator.Execute(state,f.Command);
                coreTicks+=Stopwatch.GetTimestamp()-start;
                using var match=engine.Load(f.NativeState);using var command=match.DecodeCommand(f.NativeCommand);
                start=Stopwatch.GetTimestamp();var result=match.Execute(command);
                nativeTicks+=Stopwatch.GetTimestamp()-start;
                if(!result.Ok) throw new InvalidOperationException(result.Error);
            }
            if(round>0) runs.Add(new {round,commands=fixtures.Count,
                core_seconds=(double)coreTicks/Stopwatch.Frequency,
                native_seconds=(double)nativeTicks/Stopwatch.Frequency,
                core_clone_seconds=(double)cloneTicks/Stopwatch.Frequency,
                core_commands_per_second=fixtures.Count*Stopwatch.Frequency/(double)coreTicks,
                native_commands_per_second=fixtures.Count*Stopwatch.Frequency/(double)nativeTicks});
        }
        var report=new {target=new {client="2.17.3.16375",rules=123,data=28},runs,
            scope="Identical 573 captured command scenarios, three measured rounds after warmup. Core command expansion and mutation versus original ActionManager.ExecuteCommand with decoded input. Excludes state loading, JSON, native decoding, legality enumeration, AI, observation and IPC. Core initial clone cost is reported separately; per-action snapshots inside Execute are included. Timings are specific to these scenarios and this host."};
        var json=JsonSerializer.Serialize(report,new JsonSerializerOptions {WriteIndented=true});
        File.WriteAllText(output,json);Console.WriteLine(json);return 0;
    }
}
