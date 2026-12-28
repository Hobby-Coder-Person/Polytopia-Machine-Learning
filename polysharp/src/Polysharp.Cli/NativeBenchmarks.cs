using System.Diagnostics;
using System.Text.Json;
using Polysharp.Native;

static class NativeBenchmarks
{
    /// <summary>
    /// Agent steps through <see cref="NativeEnvironment"/> with a seeded uniform-random policy: opponent AI, execution,
    /// legal enumeration and observations, as in training (no IPC or inference).
    /// Usage: env [episodes] [size] [players] [max_turns] [--raw] [--selfplay].
    /// </summary>
    static int Environment(string[] args)
    {
        var positional=args.Where(a=>!a.StartsWith("--")).Select(int.Parse).ToArray();
        int Arg(int i,int fallback) => positional.Length>i ? positional[i]:fallback;
        var episodes=Arg(0,20);var size=Arg(1,11);var players=Arg(2,2);var maxTurns=Arg(3,30);
        var raw=args.Contains("--raw");var selfPlay=args.Contains("--selfplay");
        int[] pool=[4,5,2,3,6,7,8,9,10,11,12,13,14,15,16,17];
        using var engine=new NativeEngine();var random=new Random(7);
        var agents=selfPlay ? Enumerable.Range(1,players).Select(p=>(byte)p).ToArray():[(byte)1];
        using var env=new NativeEnvironment(engine,maxTurns:maxTurns,agents:agents,exploredActionsOnly:!raw) { IncludeCommandBytes=false };
        var timer=Stopwatch.StartNew();long steps=0,actions=0;var maxActions=0;
        for(var i=0;i<episodes;i++)
        {
            var result=env.Reset(new(Seed:80000+i,Size:size,Tribes:pool[..players],HumanPlayers:agents.Length));
            while(!result.Terminated && !result.Truncated)
            {
                actions+=result.ActionCount;maxActions=Math.Max(maxActions,result.ActionCount);
                result=env.Step(random.Next(result.ActionCount));steps++;
            }
        }
        timer.Stop();var t=env.Timings;
        Console.WriteLine(JsonSerializer.Serialize(new { backend="native-csharp-env",episodes,size,players,max_turns=maxTurns,
            explored_actions_only=!raw,self_play=selfPlay,agent_steps=steps,mean_legal_actions=(double)actions/Math.Max(steps,1),max_legal_actions=maxActions,
            seconds=timer.Elapsed.TotalSeconds,agent_steps_per_second=steps/timer.Elapsed.TotalSeconds,
            stage_seconds=new { ai=t.Ai.TotalSeconds,execute=t.Execute.TotalSeconds,legal=t.Legal.TotalSeconds,observe=t.Observe.TotalSeconds },
            ai_commands=t.AiCommands,working_set_mb=System.Diagnostics.Process.GetCurrentProcess().WorkingSet64>>20,
            peak_working_set_mb=System.Diagnostics.Process.GetCurrentProcess().PeakWorkingSet64>>20 },new JsonSerializerOptions { WriteIndented=true }));
        return 0;
    }

    public static int Run(string[] args)
    {
        if(args.Length>0 && args[0]=="env") return Environment(args[1..]);
        var games=args.Length>0 ? int.Parse(args[0]):20;
        var ml=args.Length>1 && args[1]=="ml";
        using var engine=new NativeEngine();
        var timer=Stopwatch.StartNew();
        var steps=0;var turns=0;var ended=0;
        for(var i=0;i<games;i++)
        {
            using var match=engine.NewMatch(new(Seed:80000+i));
            var start=match.Start();if(!start.Ok) throw new Exception(start.Error);
            var limit=100000;
            while(!match.IsOver && limit-->0)
            {
                if(ml && match.ActivePlayer!=255)
                {
                    using var actions=match.LegalActions();
                    _=match.Observe(legalActionCount:actions.Count);
                }
                var result=match.StepAi();if(!result.Ok) throw new Exception(result.Error);
                steps++;
            }
            if (!match.IsOver) throw new Exception("Match exceeded command limit");
            turns+=match.Turn;ended++;
        }
        timer.Stop();
        Console.WriteLine(JsonSerializer.Serialize(new { backend="native-csharp",game_version=engine.GameVersion,data_version=engine.DataVersion,
            games=ended,steps,turns,ml,seconds=timer.Elapsed.TotalSeconds,moves_per_second=steps/timer.Elapsed.TotalSeconds },new JsonSerializerOptions { WriteIndented=true }));
        return 0;
    }
}
