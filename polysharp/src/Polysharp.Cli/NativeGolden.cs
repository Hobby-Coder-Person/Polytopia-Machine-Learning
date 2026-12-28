using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text.Json;
using Polysharp.Native;

/// <summary>Exact ML-interface regression: ordered legal lists and observations over fixed serialized states.</summary>
static class NativeGolden
{
    /// <summary>Samples serialized states from AI games on larger maps, for golden inputs beyond the 11×11 fixtures.</summary>
    public static int States(string path)
    {
        using var engine=new NativeEngine();using var output=new StreamWriter(path);var written=0;
        var configurations=new (int Size,int[] Tribes,int Preset)[] { (16,[4,17,9,12],3),(20,[2,6,10,14,16,15],5),(30,[3,5,7,8,11,13,4,17],1) };
        foreach(var (size,tribes,preset) in configurations)
        {
            using var match=engine.NewMatch(new(Seed:90000+size,Size:size,MapPreset:preset,Tribes:tribes,TurnLimit:40));
            var start=match.Start();if(!start.Ok) throw new Exception(start.Error);
            for(var step=0;!match.IsOver && step<6000;step++)
            {
                if(step%40==7 && match.ActivePlayer!=255) { output.WriteLine(JsonSerializer.Serialize(new { kind=$"sample{size}",state=Convert.ToBase64String(match.Serialize()) }));written++; }
                var result=match.StepAi();if(!result.Ok) throw new Exception(result.Error);
            }
        }
        Console.WriteLine(JsonSerializer.Serialize(new { states=written,path }));
        return 0;
    }

    static string Hash(ReadOnlySpan<byte> bytes) => Convert.ToHexString(SHA256.HashData(bytes))[..16];

    public static int Run(string output,string[] inputs)
    {
        using var engine=new NativeEngine();var cases=new List<object>();
        var legalTime=TimeSpan.Zero;var observeTime=TimeSpan.Zero;var actions=0;
        foreach(var input in inputs)
            foreach(var line in File.ReadLines(input))
            {
                using var fixture=JsonDocument.Parse(line);var f=fixture.RootElement;
                var blob=Convert.FromBase64String((f.TryGetProperty("before",out var before) ? before:f.GetProperty("state")).GetString()!);
                using var match=engine.Load(blob);
                var active=match.ActivePlayer;var viewer=active==255 ? (byte)1:active;
                var timer=Stopwatch.StartNew();
                using var legal=match.LegalActions();
                legalTime+=timer.Elapsed;
                var bytes=legal.Commands.Select(match.CommandBytes).ToArray();
                var names=legal.Commands.Select(c=>c.Class.Name).ToArray();
                actions+=bytes.Length;
                timer.Restart();
                var fog=match.Observe(viewer,false,legal.Count);var all=match.Observe(viewer,true,legal.Count);
                observeTime+=timer.Elapsed;
                cases.Add(new
                {
                    kind=f.TryGetProperty("kind",out var kind) ? kind.GetString():null,active,
                    legal=Hash(bytes.SelectMany(b=>BitConverter.GetBytes(b.Length).Concat(b)).ToArray()),count=bytes.Length,
                    names=Hash(System.Text.Encoding.UTF8.GetBytes(string.Join(",",names))),
                    fog=Hash(MemoryMarshal.AsBytes(fog.Planes.AsSpan())),fog_scalars=fog.Scalars,
                    omniscient=Hash(MemoryMarshal.AsBytes(all.Planes.AsSpan())),
                    scores=match.Scores().Select(s=>new[] { s.Id,s.Stars,s.Score,s.Cities,s.Kills,s.Casualties,s.Tribe }).ToArray(),
                    turn=match.Turn,phase=match.Phase,winner=match.Winner,
                });
            }
        File.WriteAllText(output,JsonSerializer.Serialize(cases,new JsonSerializerOptions { WriteIndented=true }));
        Console.WriteLine(JsonSerializer.Serialize(new { cases=cases.Count,actions,legal_seconds=legalTime.TotalSeconds,observe_seconds=observeTime.TotalSeconds,output }));
        return 0;
    }
}
