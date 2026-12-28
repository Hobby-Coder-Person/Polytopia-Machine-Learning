using System.Diagnostics;

namespace Polysharp.Native;

/// <summary>
/// One decision point. <see cref="Agent"/> is the controlled player to act next (the last actor once the episode
/// ends). <see cref="Reward"/> belongs to the player who took the step; <see cref="Rewards"/> has one entry per
/// controlled player, in <see cref="NativeEnvironment.Agents"/> order, accumulated since the previous result.
/// <see cref="Actions"/> is null when command bytes are disabled; <see cref="ActionFeatures"/> is always present.
/// </summary>
public sealed record EnvironmentResult(Observation Observation,float Reward,bool Terminated,bool Truncated,
    byte Agent,int Turn,int Phase,byte? Winner,string[] ActionNames,byte[][]? Actions,IReadOnlyList<PlayerScore> Scores,
    int[] ActionFeatures,float[] Rewards)
{
    public int ActionCount => ActionNames.Length;
    /// <summary>With <see cref="NativeEnvironment.ExpertLabels"/>: the index of the built-in AI's own choice in the legal
    /// list, -1 when not requested, -2 when the AI's command is not in the list.</summary>
    public int ExpertAction { get; init; }=-1;
    /// <summary>The AI command's class when it is not in the legal list (<see cref="ExpertAction"/> -2).</summary>
    public string? ExpertMissing { get; init; }
}

/// <summary>Cumulative wall time per environment stage, for finding the bottleneck of a training loop.</summary>
public sealed class EnvironmentTimings
{
    public TimeSpan Ai, Execute, Legal, Observe;
    public long AiCommands, AgentCommands;
    public void Reset() { Ai=Execute=Legal=Observe=TimeSpan.Zero;AiCommands=AgentCommands=0; }
    public override string ToString() =>
        $"ai {Ai.TotalSeconds:F3}s/{AiCommands} cmds, execute {Execute.TotalSeconds:F3}s/{AgentCommands}, legal {Legal.TotalSeconds:F3}s, observe {Observe.TotalSeconds:F3}s";
}

/// <summary>
/// Episodes where some players are controlled by the caller and the rest by the installed game's AI.
/// One controlled player gives single-agent training; several give self-play with turn-based control.
/// One owner thread per process.
/// </summary>
public sealed class NativeEnvironment : IDisposable
{
    public NativeEngine Engine { get; }
    public NativeMatch? Match { get; private set; }
    /// <summary>The first controlled player.</summary>
    public byte Agent => Agents[0];
    public byte[] Agents { get; }
    public int MaxTurns { get; }
    public bool Omniscient { get; }
    /// <summary>Drop legal commands that touch tiles the acting player has never explored.</summary>
    public bool ExploredActionsOnly { get; }
    /// <summary>Serialize every legal command into <see cref="EnvironmentResult.Actions"/>.</summary>
    public bool IncludeCommandBytes { get; set; }=true;
    public EnvironmentTimings Timings { get; }=new();
    /// <summary>Label every decision with the built-in AI's choice for the acting player (imitation data).</summary>
    public bool ExpertLabels { get; set; }
    LegalActionSet? legal;
    NativeObject? expert;
    readonly int[] previousScores;
    byte actor;
    bool truncated;
    public NativeEnvironment(NativeEngine engine,byte agent=1,int maxTurns=1000,bool omniscient=false,byte[]? agents=null,bool exploredActionsOnly=false)
    {
        Agents=agents is { Length: >0 } ? agents.Distinct().ToArray():[agent];
        if(Agents.Any(a => a is 0 or 255) || maxTurns<1) throw new ArgumentOutOfRangeException(nameof(agent));
        Engine=engine;MaxTurns=maxTurns;Omniscient=omniscient;ExploredActionsOnly=exploredActionsOnly && !omniscient;
        previousScores=new int[Agents.Length];actor=Agents[0];
    }
    bool Controlled(byte player) => Array.IndexOf(Agents,player)>=0;
    public EnvironmentResult Reset(MatchSettings? settings=null)
    {
        settings ??=new();
        if(Agents.Max()>(settings.Tribes?.Length ?? 2)) throw new ArgumentException("Agent slot is outside this match");
        var fresh=Engine.NewMatch(settings);
        try
        {
            foreach(var id in Agents)
            {
                using var agent=fresh.Player(id);
                using(var ignored=agent.Call("set_AutoPlay",NativeArg.Bool(false))) { }
            }
            var start=fresh.Start();if(!start.Ok) throw new InvalidOperationException(start.Error);
            Replace(fresh);
        }
        catch { fresh.Dispose();throw; }
        return Begin();
    }
    public EnvironmentResult Load(byte[] state)
    {
        var fresh=Engine.Load(state);
        try { foreach(var id in Agents) { using var player=fresh.Player(id); } Replace(fresh); }
        catch { fresh.Dispose();throw; }
        return Begin();
    }
    EnvironmentResult Begin()
    {
        Advance();
        for(var i=0;i<Agents.Length;i++) previousScores[i]=Match!.ScoreOf(Agents[i]).Score;
        actor=Current();
        return Result(new float[Agents.Length],0);
    }
    void Replace(NativeMatch fresh)
    {
        Forget();Match?.Dispose();Match=fresh;truncated=false;
    }
    void Forget() { legal?.Dispose();legal=null;expert?.Dispose();expert=null; }
    byte Current() { var m=Match!;return !m.IsOver && !truncated && Controlled(m.ActivePlayer) ? m.ActivePlayer:actor; }
    void Advance()
    {
        var m=Match!;var guard=200000;var start=Stopwatch.GetTimestamp();
        while(!m.IsOver && m.Turn<MaxTurns && !Controlled(m.ActivePlayer))
        {
            if(guard--==0) throw new InvalidOperationException("AI failed to return control within 200,000 commands");
            var result=m.StepAi();if(!result.Ok) throw new InvalidOperationException(result.Error);
            Timings.AiCommands++;
        }
        Timings.Ai+=Stopwatch.GetElapsedTime(start);
        truncated=!m.IsOver && m.Turn>=MaxTurns;
    }
    public LegalActionSet LegalActions()
    {
        if(Match is null) throw new InvalidOperationException("Reset or load an episode first");
        if(legal is not null) return legal;
        var start=Stopwatch.GetTimestamp();
        legal=truncated || Match.IsOver ? LegalActionSet.Empty:Match.LegalActions(Match.ActivePlayer,ExploredActionsOnly);
        Timings.Legal+=Stopwatch.GetElapsedTime(start);
        return legal;
    }
    public EnvironmentResult Step(int action)
    {
        var commands=LegalActions();
        if(action<0 || action>=commands.Count) throw new ArgumentOutOfRangeException(nameof(action),"Action index is outside the current legal list");
        return Execute(commands.Commands[action]);
    }
    public EnvironmentResult Step(byte[] encodedCommand)
    {
        if(Match is null || Match.IsOver || truncated) throw new InvalidOperationException("Episode is not running");
        var commands=LegalActions();
        if(!Enumerable.Range(0,commands.Count).Any(i => commands.Bytes(i).AsSpan().SequenceEqual(encodedCommand)))
            throw new ArgumentException("Encoded command is outside the current legal list");
        using var command=Match.DecodeCommand(encodedCommand);return Execute(command);
    }
    EnvironmentResult Execute(NativeObject command)
    {
        var m=Match!;var start=Stopwatch.GetTimestamp();
        var stepper=m.ActivePlayer;
        if(command.Pointer==expert?.Pointer) expert=null;   // executed below; the caller's using releases it
        var valid=m.IsValid(command);if(!valid.Ok) throw new InvalidOperationException(valid.Error);
        var result=m.Execute(command);if(!result.Ok) throw new InvalidOperationException(result.Error);
        Timings.Execute+=Stopwatch.GetElapsedTime(start);Timings.AgentCommands++;
        Forget();Advance();
        var rewards=new float[Agents.Length];var winner=m.IsOver ? m.Winner:null;
        for(var i=0;i<Agents.Length;i++)
        {
            var score=m.ScoreOf(Agents[i]).Score;rewards[i]=(score-previousScores[i])/100f;previousScores[i]=score;
            if(m.IsOver) rewards[i]+=winner==Agents[i] ? 1:-1;
        }
        actor=stepper;actor=Current();
        return Result(rewards,rewards[Array.IndexOf(Agents,stepper)]);
    }
    /// <summary>The built-in AI's command for the acting player (cached until the state changes); null means end turn.</summary>
    NativeObject? ExpertCommand()
    {
        if(expert is not null) return expert;
        var start=Stopwatch.GetTimestamp();
        expert=Match!.AiCommand();
        Timings.Ai+=Stopwatch.GetElapsedTime(start);
        return expert;
    }
    string? missing;
    int ExpertIndex(LegalActionSet actions)
    {
        var m=Match!;missing=null;
        if(m.IsOver || truncated || actions.Count==0) return -1;
        var command=ExpertCommand();
        var name=command is null ? "EndTurnCommand":command.Class.Name;
        var encoded=command is null ? null:m.CommandBytes(command);
        for(var i=0;i<actions.Count;i++)
        {
            if(actions.Names[i]!=name) continue;
            if(encoded is null || actions.Bytes(i).AsSpan().SequenceEqual(encoded)) return i;
        }
        missing=name;
        return -2;
    }
    /// <summary>Play the built-in AI's own command for the acting controlled player.</summary>
    public EnvironmentResult StepExpert()
    {
        if(Match is null || Match.IsOver || truncated) throw new InvalidOperationException("Episode is not running");
        var command=ExpertCommand();
        if(command is null)
        {
            using var end=Engine.CommandClass("EndTurnCommand").New(NativeArg.Byte(Match.ActivePlayer));
            return Execute(end);
        }
        using(command) return Execute(command);
    }
    /// <summary>The current decision point without advancing.</summary>
    public EnvironmentResult Result(float reward=0) => Result(new float[Agents.Length],reward);
    EnvironmentResult Result(float[] rewards,float reward)
    {
        var m=Match ?? throw new InvalidOperationException("Reset or load an episode first");
        var actions=LegalActions();missing=null;
        var start=Stopwatch.GetTimestamp();
        var observation=m.Observe(actor,Omniscient,actions.Count);
        Timings.Observe+=Stopwatch.GetElapsedTime(start);
        return new(observation,reward,m.IsOver,truncated,actor,m.Turn,m.Phase,m.Winner,actions.Names,
            IncludeCommandBytes ? actions.AllBytes():null,m.Scores(),actions.Features,rewards)
            { ExpertAction=ExpertLabels ? ExpertIndex(actions):-1,ExpertMissing=missing };
    }
    public byte[] Save() => Match?.Serialize() ?? throw new InvalidOperationException("No episode");
    public void Dispose() { Forget();Match?.Dispose();Match=null; }
}
