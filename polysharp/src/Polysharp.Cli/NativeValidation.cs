using System.Diagnostics;
using System.Text.Json;
using Polysharp.Native;

static class NativeValidation
{
    public static int Run()
    {
        using var engine=new NativeEngine();var checks=0;var commands=0;var kinds=new HashSet<string>();
        void Check(bool condition,string message) { checks++;if(!condition) throw new Exception(message); }
        var timer=Stopwatch.StartNew();
        foreach(var mode in Enumerable.Range(1,6))
        {
            using var match=engine.NewMatch(new(Seed:82000+mode,Mode:mode));
            using var settings=match.State.Call("get_Settings");
            using var configured=settings.Call("get_BaseGameMode");
            Check(configured.Int32==mode,"Requested base game mode was not applied");
            using var rules=settings.GetObject("rules");
            using var turnLimit=rules.Call("get_TurnLimit");using var scoreLimit=rules.Call("get_ScoreLimit");
            using var capitals=rules.Call("get_WinByCapital");using var extermination=rules.Call("get_WinByExtermination");
            Check(turnLimit.Int32==(mode==1?30:0),"Incorrect mode turn limit");
            Check(scoreLimit.Int32==(mode==3?10000:0),"Incorrect mode score limit");
            Check(capitals.Bool==(mode==4),"Incorrect mode capital victory");
            Check(extermination.Bool==(mode is 2 or 4),"Incorrect mode extermination victory");
        }
        foreach(var tribe in Enumerable.Range(2,16))
        {
            using var env=new NativeEnvironment(engine,maxTurns:30);
            var result=env.Reset(new(Seed:81000+tribe,Tribes:[tribe,4]));
            Check(result.Observation.Planes.Length==24*121,"Observation shape");
            Check(result.Observation.Planes.Skip(14*121).Take(121).Count(v=>v!=0)<121,"Fog must hide unexplored tiles");
            Check(result.Scores.Count==2,"Player count");
            var before=env.Save();
            try { env.Step(-1);throw new Exception("Negative action accepted"); } catch(ArgumentOutOfRangeException) { }
            Check(before.SequenceEqual(env.Save()),"Rejected action changed state");
            for(var step=0;!result.Terminated && !result.Truncated && step<2000;step++)
            {
                var actions=env.LegalActions();Check(actions.Count>0,"Live agent has no legal actions");
                foreach(var action in actions.Commands) { Check(env.Match!.IsValid(action).Ok,"Invalid legal action");kinds.Add(action.Class.Name); }
                CheckFeatures(actions);
                CheckExploredFilter(env.Match!,actions);
                // Take native AI decisions when offered; city choices remain available to the policy.
                using var ai=env.Match!.AiCommand();
                var bytes=ai is null ? null:env.Match.CommandBytes(ai);
                var index=bytes is null ? -1:Array.FindIndex(result.Actions!,a=>a.AsSpan().SequenceEqual(bytes));
                if(index<0) index=Array.IndexOf(result.ActionNames,"EndTurnCommand");
                if(index<0) index=0;
                if(step%37==0)
                {
                    using var clone=env.Match.Clone();var cloned=clone.Serialize();
                    using var clone2=engine.Load(cloned);
                    Check(cloned.SequenceEqual(clone2.Serialize()),"Serialization must be idempotent after normalization");
                    Check(clone.Turn==env.Match.Turn && clone.ActivePlayer==env.Match.ActivePlayer,"Clone metadata mismatch");
                    Check(clone.Scores().SequenceEqual(env.Match.Scores()),"Clone scores mismatch");
                    using var command=clone.DecodeCommand(result.Actions![index]);
                    Check(clone.IsValid(command).Ok,"Wire command invalid after clone");
                    var advanced=clone.Execute(command);Check(advanced.Ok,advanced.Error ?? "Clone command failed");
                    GC.Collect();GC.WaitForPendingFinalizers();
                    engine.Runtime.Collect();
                    Check(env.Match.IsValid(actions.Commands[index]).Ok,"Roots failed across CLR collection");
                }
                result=env.Step(index);commands++;
                foreach(var value in result.Observation.Planes) Check(float.IsFinite(value),"Non-finite observation");
            }
            Check(result.Terminated || result.Truncated,"Episode exceeded command guard");
            if(result.Terminated) Check(result.Winner is not null,"Terminal game has no winner");
            Check(result.Actions!.Length==0,"Ended episode still offers actions");
        }
        // Turn-based self-play: both slots are controlled, with the fog-respecting action list.
        var selfPlaySteps=0;var random=new Random(5);
        foreach(var seed in new[] { 83001,83002,83003 })
        {
            using var env=new NativeEnvironment(engine,maxTurns:12,agents:[1,2],exploredActionsOnly:true) { IncludeCommandBytes=false };
            var result=env.Reset(new(Seed:seed,Tribes:[seed%16+2,9],HumanPlayers:2));
            var actors=new HashSet<byte>();float[] totals=[0,0];var initial=result.Scores.ToDictionary(p=>p.Id,p=>p.Score);
            while(!result.Terminated && !result.Truncated)
            {
                Check(result.Agent is 1 or 2 && result.Agent==env.Match!.ActivePlayer,"Self-play control returned to an uncontrolled player");
                Check(result.ActionFeatures.Length==result.ActionCount*LegalActionSet.FeatureWidth,"Feature matrix shape");
                actors.Add(result.Agent);
                var actor=result.Agent;
                result=env.Step(random.Next(result.ActionCount));selfPlaySteps++;
                Check(result.Rewards.Length==2 && result.Reward==result.Rewards[actor-1],"Reward belongs to the acting player");
                totals[0]+=result.Rewards[0];totals[1]+=result.Rewards[1];
            }
            Check(actors.SetEquals([1,2]),"Both self-play slots acted");
            Check(env.Timings.AiCommands<=2*env.Match!.Turn+2,"Self-play must not run the original AI for controlled players");
            var winner=env.Match.Winner;
            for(var i=0;i<2;i++)
            {
                var id=(byte)(i+1);var outcome=result.Terminated ? (winner==id ? 1:-1):0;
                Check(Math.Abs(totals[i]-((env.Match.ScoreOf(id).Score-initial[id])/100f+outcome))<1e-3,"Rewards sum to the score change and outcome");
            }
        }
        timer.Stop();
        Console.WriteLine(JsonSerializer.Serialize(new { backend="native-csharp",engine.GameVersion,engine.DataVersion,checks,commands,
            tribes=16,modes=6,self_play_steps=selfPlaySteps,passed=true,command_types=kinds.Order().ToArray(),seconds=timer.Elapsed.TotalSeconds },new JsonSerializerOptions { WriteIndented=true }));
        return 0;

        void CheckFeatures(LegalActionSet actions)
        {
            Check(actions.Features.Length==actions.Count*LegalActionSet.FeatureWidth,"Feature matrix shape");
            for(var i=0;i<actions.Count;i++)
            {
                var kind=actions.Features[i*LegalActionSet.FeatureWidth];
                Check(kind>=0 ? LegalActionSet.Kinds[kind]==actions.Names[i]:!LegalActionSet.Kinds.Contains(actions.Names[i]),"Feature kind matches command class");
            }
        }
        void CheckExploredFilter(NativeMatch match,LegalActionSet raw)
        {
            using var filtered=match.LegalActions(exploredOnly:true);
            var player=match.ActivePlayer;var k=0;
            for(var i=0;i<raw.Count;i++)
            {
                var row=raw.Features.AsSpan(i*LegalActionSet.FeatureWidth,LegalActionSet.FeatureWidth);
                var hidden=row[6]<0 && (!match.Explored(row[1],row[2],player) || !match.Explored(row[3],row[4],player));
                if(hidden) continue;
                Check(k<filtered.Count && filtered.Bytes(k).AsSpan().SequenceEqual(raw.Bytes(i)),"Explored-only list is the raw list minus unexplored tile commands, in order");
                k++;
            }
            Check(k==filtered.Count,"Explored-only list has no extra commands");
        }
    }
}
