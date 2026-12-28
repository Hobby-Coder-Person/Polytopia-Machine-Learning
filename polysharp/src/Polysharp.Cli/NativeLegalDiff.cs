using System.Diagnostics;
using System.Text.Json;
using Polysharp.Native;

/// <summary>
/// Exactness check for the legal-action fast path: at every decision of long, crowded games the ordered legal list
/// is computed twice, with <see cref="NativeMatch.FullValidation"/> off (fast) and on (every candidate validated by
/// the engine), and the encoded commands must match one for one. Games alternate between the original Crazy AI
/// playing every seat and uniformly random legal play (which reaches stranded and zero-movement units).
/// </summary>
static class NativeLegalDiff
{
    public static int Run(string[] args)
    {
        int Arg(string name,int fallback) { var i=Array.IndexOf(args,name);return i>=0 ? int.Parse(args[i+1]):fallback; }
        var games=Arg("--games",2);var size=Arg("--size",30);var players=Arg("--players",16);var turns=Arg("--turns",100);
        var mode=Arg("--mode",2);var seed=Arg("--seed",81000);var random=Array.IndexOf(args,"--random")>=0;
        var bothRandom=Array.IndexOf(args,"--alternate")>=0;
        var reportPath=Array.IndexOf(args,"--report") is var r and >=0 ? args[r+1]:null;
        using var engine=new NativeEngine();
        long decisions=0,actions=0,mismatches=0;var fastTicks=0L;var fullTicks=0L;var examples=new List<object>();var perGame=new List<object>();
        var clock=Stopwatch.StartNew();
        for(var g=0;g<games;g++)
        {
            var tribes=Enumerable.Range(0,players).Select(i=>2+(i+g*5)%16).ToArray();
            var playRandom=bothRandom ? g%2==1:random;var rng=new Random(seed+g);
            var preset=1+(g%6);
            using var match=engine.NewMatch(new(Seed:seed+g,Size:size,MapPreset:preset,Mode:mode,Difficulty:3,Tribes:tribes,
                TurnLimit:mode==1 ? turns:null));
            var started=match.Start();if(!started.Ok) throw new Exception(started.Error);
            long gameDecisions=0,gameMismatches=0;
            for(var step=0;!match.IsOver && match.Turn<turns && step<2_000_000;step++)
            {
                var player=match.ActivePlayer;
                LegalActionSet? fast=null;
                if(player!=255)
                {
                    var t=Stopwatch.GetTimestamp();
                    NativeMatch.FullValidation=false;fast=match.LegalActions(player,true);
                    fastTicks+=Stopwatch.GetTimestamp()-t;t=Stopwatch.GetTimestamp();
                    NativeMatch.FullValidation=true;using var full=match.LegalActions(player,true);
                    fullTicks+=Stopwatch.GetTimestamp()-t;NativeMatch.FullValidation=false;
                    decisions++;gameDecisions++;actions+=full.Count;
                    var same=fast.Count==full.Count;
                    for(var i=0;same && i<full.Count;i++) same=fast.Bytes(i).AsSpan().SequenceEqual(full.Bytes(i));
                    if(!same)
                    {
                        mismatches++;gameMismatches++;
                        if(examples.Count<20)
                        {
                            var fastSet=Enumerable.Range(0,fast.Count).Select(i=>Convert.ToBase64String(fast.Bytes(i))).ToHashSet();
                            var fullSet=Enumerable.Range(0,full.Count).Select(i=>Convert.ToBase64String(full.Bytes(i))).ToHashSet();
                            examples.Add(new { game=g,turn=match.Turn,player,fast=fast.Count,full=full.Count,
                                extra_in_fast=Enumerable.Range(0,fast.Count).Where(i=>!fullSet.Contains(Convert.ToBase64String(fast.Bytes(i)))).Select(i=>fast.Names[i]+" "+string.Join(',',fast.Features.Skip(i*7).Take(7))).ToArray(),
                                missing_in_fast=Enumerable.Range(0,full.Count).Where(i=>!fastSet.Contains(Convert.ToBase64String(full.Bytes(i)))).Select(i=>full.Names[i]+" "+string.Join(',',full.Features.Skip(i*7).Take(7))).ToArray(),
                                state=Convert.ToBase64String(match.Serialize()) });
                        }
                    }
                }
                StepResult result;
                if(playRandom && fast is { Count: >0 })
                    result=match.Execute(fast.Commands[rng.Next(fast.Count)]);
                else
                    result=match.StepAi();
                fast?.Dispose();
                if(!result.Ok) throw new Exception($"game {g} turn {match.Turn}: {result.Error}");
            }
            perGame.Add(new { game=g,seed=seed+g,preset,tribes,random=playRandom,turn=match.Turn,over=match.IsOver,decisions=gameDecisions,mismatches=gameMismatches });
            Console.Error.WriteLine(JsonSerializer.Serialize(perGame[^1]));
        }
        var report=new { passed=mismatches==0,decisions,legal_actions=actions,mismatches,size,players,turns,mode,
            fast_ms_per_decision=Math.Round(fastTicks*1000.0/Stopwatch.Frequency/Math.Max(1,decisions),3),
            full_ms_per_decision=Math.Round(fullTicks*1000.0/Stopwatch.Frequency/Math.Max(1,decisions),3),
            seconds=Math.Round(clock.Elapsed.TotalSeconds,1),games=perGame,examples,
            scope="Ordered legal command bytes, fast path versus full engine validation, at every decision of these games." };
        var json=JsonSerializer.Serialize(report,new JsonSerializerOptions { WriteIndented=true });
        if(reportPath is not null) File.WriteAllText(reportPath,json);
        Console.WriteLine(json);
        return mismatches==0 ? 0:2;
    }
}
