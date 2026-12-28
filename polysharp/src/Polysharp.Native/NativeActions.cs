using System.Diagnostics;

namespace Polysharp.Native;

/// <summary>Opt-in cost breakdown of <see cref="NativeMatch.LegalActions"/> (diagnostics only; off by default).</summary>
public static class LegalProfile
{
    public static bool Enabled;
    public static readonly Dictionary<string,(long Ticks,long Calls,long Rejected)> Stages=new();
    public static readonly List<string> Rejections=new();
    internal static long Start() => Enabled ? Stopwatch.GetTimestamp():0;
    internal static void Stop(string stage,long start,bool rejected=false)
    {
        if(!Enabled) return;
        var (ticks,calls,bad)=Stages.GetValueOrDefault(stage);
        Stages[stage]=(ticks+Stopwatch.GetTimestamp()-start,calls+1,bad+(rejected ? 1:0));
    }
}

/// <summary>
/// A native legal-action list owns roots until disposed. Indices apply to the state that produced it.
/// <see cref="Features"/> holds <see cref="FeatureWidth"/> int32 values per command:
/// kind, origin x, origin y, target x, target y, parameter, opponent (-1 when absent).
/// </summary>
public sealed class LegalActionSet : IDisposable
{
    public const int FeatureWidth=7;
    /// <summary>Stable command-kind ids for <see cref="Features"/> column 0. Unlisted kinds are -1.</summary>
    public static readonly string[] Kinds=["EndTurnCommand","MoveCommand","AttackCommand","BuildCommand","TrainCommand","ResearchCommand",
        "CaptureCommand","CityRewardCommand","UpgradeCommand","PromoteCommand","RecoverCommand","HealOthersCommand","DisbandCommand",
        "DestroyCommand","ExamineRuinsCommand","ExplodeCommand","BreakIceCommand","FreezeAreaCommand","ClearTileEffectCommand",
        "DisembarkCommand","SwarmCommand","PeaceTreatyCommand","PeaceRequestResponseCommand","BreakPeaceCommand",
        "EstablishEmbassyCommand","DestroyEmbassyCommand","BoostCommand","DecomposeCommand","FloodCommand","HideCommand","StayCommand"];
    public static readonly string[] FeatureColumns=["kind","origin_x","origin_y","target_x","target_y","parameter","opponent"];
    readonly NativeMatch? match;
    readonly byte[]?[] bytes;
    public IReadOnlyList<NativeObject> Commands { get; }
    public string[] Names { get; }
    /// <summary>Row-major <c>Count × FeatureWidth</c> command parameters.</summary>
    public int[] Features { get; }
    internal LegalActionSet(List<NativeObject> commands,NativeMatch? match)
    {
        Commands=commands;this.match=match;bytes=new byte[commands.Count][];
        Names=new string[commands.Count];Features=new int[commands.Count*FeatureWidth];
        for(var i=0;i<commands.Count;i++)
        {
            var cls=commands[i].Class;Names[i]=cls.Name;
            var row=Features.AsSpan(i*FeatureWidth,FeatureWidth);
            if(match is null) row.Fill(-1);else match.Engine.Shape(cls.Pointer).Write(commands[i].Pointer,row);
        }
    }
    public static LegalActionSet Empty => new([],null);
    public int Count => Commands.Count;
    /// <summary>Original encoded command bytes, serialized on first request.</summary>
    public byte[] Bytes(int index) => bytes[index] ??= (match ?? throw new InvalidOperationException("No match")).CommandBytes(Commands[index]);
    public byte[][] AllBytes() => Enumerable.Range(0,Count).Select(Bytes).ToArray();
    public void Dispose() { foreach(var command in Commands) command.Dispose(); }
}

/// <summary>Where a command class keeps its coordinates and parameters.</summary>
internal sealed unsafe class CommandShape
{
    readonly int kind, origin, target, parameter, parameterSize=4, opponent;
    internal readonly int Size;
    public CommandShape(NativeClass cls)
    {
        kind=Array.IndexOf(LegalActionSet.Kinds,cls.Name);Size=cls.InstanceSize;
        int First(params string[] names) { foreach(var name in names) { var offset=cls.TryOffset(name);if(offset>=0) return offset; } return -1; }
        origin=First("<Origin>k__BackingField","<From>k__BackingField");
        target=First("<Target>k__BackingField","<To>k__BackingField","<Coordinates>k__BackingField");
        parameter=First("<Type>k__BackingField","<Reward>k__BackingField","whatDoWeBreak","Effect");
        if(parameter<0 && (parameter=cls.TryOffset("<Accepted>k__BackingField"))>=0) parameterSize=1;
        opponent=cls.TryOffset("<OpponentId>k__BackingField");
    }
    public void Write(nint command,Span<int> row)
    {
        row[0]=kind;
        row[1]=origin<0 ? -1:*(int*)(command+origin);row[2]=origin<0 ? -1:*(int*)(command+origin+4);
        row[3]=target<0 ? -1:*(int*)(command+target);row[4]=target<0 ? -1:*(int*)(command+target+4);
        row[5]=parameter<0 ? -1:parameterSize==1 ? *(byte*)(command+parameter):*(int*)(command+parameter);
        row[6]=opponent<0 ? -1:*(byte*)(command+opponent);
    }
    /// <summary>Instance contents after the object header (commands up to 48 bytes); equal contents are equal commands.</summary>
    public (nint,long,long,long,long) Key(nint command,nint cls) => (cls,Read(command,16),Read(command,24),Read(command,32),Read(command,40));
    long Read(nint command,int offset)
    {
        if(offset+8<=Size) return *(long*)(command+offset);
        long value=0;
        for(var i=0;offset+i<Size;i++) value|=(long)*(byte*)(command+offset+i)<<(8*i);
        return value;
    }
    /// <summary>Map coordinates of a tile action. Diplomacy commands name an opponent and are not tile actions.</summary>
    public bool TileCoordinates(nint command,out int ox,out int oy,out int tx,out int ty)
    {
        ox=origin<0 ? -1:*(int*)(command+origin);oy=origin<0 ? -1:*(int*)(command+origin+4);
        tx=target<0 ? -1:*(int*)(command+target);ty=target<0 ? -1:*(int*)(command+target+4);
        return opponent<0 && (origin>=0 || target>=0);
    }
}

public sealed unsafe partial class NativeMatch
{
    static readonly int[] CityRewards=[1,2,3,4,5,6,7,8,11,13,100];
    /// <summary>Validate every candidate with the engine (the reference path). Default: POLYSHARP_FULL_VALIDATION=1.</summary>
    public static bool FullValidation=Environment.GetEnvironmentVariable("POLYSHARP_FULL_VALIDATION")=="1";
    static int LastMovement;
    static readonly string[] EnumeratorNames=["enum_unit_actions","enum_trainable_units","enum_buildable_improvements","enum_improvement_abilities"];
    public byte[] CommandBytes(NativeObject command)
    {
        // The returned array is read before any further IL2CPP allocation.
        var array=Engine.Runtime.InvokeRaw(Engine.ToByteArray,0,command,NativeArg.Int(Engine.GameVersion));
        return Engine.Runtime.ReadBytes(array);
    }
    public NativeObject DecodeCommand(byte[] bytes)
    {
        using var array=Engine.Runtime.Array(Engine.ByteClass,bytes);
        var command=NativeArg.Out();var version=NativeArg.Out(4);
        var decoded=Engine.Runtime.InvokeBool(Engine.FromByteArray,0,array,command,version);
        if(!decoded || command.PointerValue==0) throw new ArgumentException("Invalid command encoding");
        if(version.IntValue()!=Engine.GameVersion) throw new ArgumentException("Command rules version does not match the installed engine");
        return new(Engine.Runtime,command.PointerValue);
    }
    public StepResult Execute(byte[] encodedCommand)
    {
        using var command=DecodeCommand(encodedCommand);
        return Execute(command);
    }
    /// <summary>Whether a player has explored a tile (the engine's own fog record).</summary>
    public bool Explored(int x,int y,byte playerId)
    {
        var (tiles,count,width)=MapTiles();
        if(x<0 || y<0 || x>=width || y>=count/width) return true;
        return Explored(((nint*)tiles)[y*width+x],playerId);
    }
    bool Explored(nint tile,byte id)
    {
        var explorers=*(nint*)(tile+Engine.L.TileExplorers);var count=NativeLayout.Count(explorers);
        if(count==0) return false;
        var items=(byte*)NativeLayout.Items(explorers);
        for(var i=0;i<count;i++) if(items[i]==id) return true;
        return false;
    }

    /// <summary>
    /// Original-engine legal commands for a player, in a stable order. Each distinct candidate is validated once by
    /// the engine, and duplicates (equal command contents) keep their first occurrence.
    /// With <paramref name="exploredOnly"/>, tile commands whose origin or target the player has never explored are
    /// dropped and unexplored tiles are not enumerated. The engine's validator otherwise accepts roads and bridges
    /// there, which leaks map information through the action list. Diplomacy commands are kept.
    /// </summary>
    public LegalActionSet LegalActions(byte? playerId=null,bool exploredOnly=false)
    {
        Engine.Runtime.CheckThread();
        var output=new List<NativeObject>();
        var id=playerId ?? ActivePlayer;
        if(IsOver || id!=ActivePlayer) return new(output,this);
        var rt=Engine.Runtime;var L=Engine.L;
        var stateArg=NativeArg.Ref(State.Pointer);var error=NativeArg.Out();
        void AddIfValid(NativeObject command)
        {
            if(Valid(command.Pointer,error)) output.Add(command);else command.Dispose();
        }
        // Candidates in enumeration order; enumerator results are validated after duplicate removal.
        var candidates=new List<(NativeObject Command,bool Validated)>();
        try
        {
            using var trigger=TriggerCommand();
            if(trigger is not null)
            {
                if(trigger.Class.Name=="CityRewardCommand")
                {
                    var address=trigger.Address("<Coordinates>k__BackingField");
                    var position=NativeArg.Coordinate(*(int*)address,*(int*)(address+4));
                    foreach(var reward in CityRewards)
                        AddIfValid(Engine.CommandClass("CityRewardCommand").New(NativeArg.Byte(id),NativeArg.Int(reward),position));
                }
                else if(trigger.Class.Name=="PeaceRequestResponseCommand")
                {
                    var opponent=trigger.GetByte("<OpponentId>k__BackingField");
                    foreach(var accepted in new[] { true,false })
                        AddIfValid(Engine.CommandClass("PeaceRequestResponseCommand").New(NativeArg.Byte(id),NativeArg.Byte(opponent),NativeArg.Bool(accepted)));
                }
                else AddIfValid(new(rt,trigger.Pointer));
                return new(output,this);
            }
            if(id==255) { AddIfValid(Engine.CommandClass("EndTurnCommand").New(NativeArg.Byte(id)));return new(output,this); }
            using var player=Player(id);
            var playerArg=NativeArg.Ref(player.Pointer);var noUi=NativeArg.Bool(false);
            var (tiles,count,width)=MapTiles();var height=count/width;var tile=(nint*)tiles;
            void AddList(NativeObject list)
            {
                var size=NativeLayout.Count(list.Pointer);if(size==0) return;
                var items=(nint*)NativeLayout.Items(list.Pointer);
                for(var i=0;i<size;i++) candidates.Add((new NativeObject(rt,items[i]),false));
            }
            void Enumerate(int index,nint address)
            {
                var t=LegalProfile.Start();
                using var list=rt.Invoke(Engine.TileEnumerators[index],0,stateArg,playerArg,NativeArg.Ref(address),noUi);
                AddList(list);
                LegalProfile.Stop(EnumeratorNames[index],t);
            }
            // A move the engine's own move search offers is accepted without re-running MoveCommand.IsValid when the
            // unit can move (movement >= 1): that validation re-plans the same path (~21 us each, half of all legal
            // enumeration time). Every rejection observed came from units with zero movement, which are still
            // validated. `native-legal-diff` compares this path with full validation on every decision of long,
            // crowded games; set POLYSHARP_FULL_VALIDATION=1 (or NativeMatch.FullValidation) to use the reference path.
            void Trusted(NativeObject command) => candidates.Add((command,true));
            void Candidate(NativeObject command,string stage)
            {
                var t=LegalProfile.Start();var ok=Valid(command.Pointer,error);LegalProfile.Stop(stage,t,!ok);
                if(!ok && LegalProfile.Enabled && stage=="validate_move" && LegalProfile.Rejections.Count<50)
                {
                    var row=new int[7];Engine.Shape(command.Class.Pointer).Write(command.Pointer,row);
                    var target=tile[row[4]*width+row[3]];var occupant=*(nint*)(target+L.TileUnit);
                    LegalProfile.Rejections.Add($"{rt.ReadString(error.PointerValue)} | movement {LastMovement} | from ({row[1]},{row[2]}) to ({row[3]},{row[4]}) | occupant {(occupant==0 ? "none":"owner "+*(byte*)(occupant+L.UnitOwner))}");
                }
                if(ok) candidates.Add((command,true));else command.Dispose();
            }
            var moveClass=Engine.CommandClass("MoveCommand");var attackClass=Engine.CommandClass("AttackCommand");
            for(var i=0;i<count;i++)
            {
                var address=tile[i];var unit=*(nint*)(address+L.TileUnit);
                var ownUnit=unit!=0 && *(byte*)(unit+L.UnitOwner)==id;
                if(*(byte*)(address+L.TileOwner)==id || ownUnit)
                {
                    Enumerate(0,address);
                    Enumerate(1,address);
                }
                // Roads, bridges and ice abilities can be legal outside owned territory.
                // Native validity is authoritative, including its treatment of fog.
                if(!exploredOnly || Explored(address,id))
                {
                    Enumerate(2,address);
                    Enumerate(3,address);
                }
                if(!ownUnit) continue;
                var unitArg=NativeArg.Ref(unit);
                var x=*(int*)(unit+L.UnitCoordinates);var y=*(int*)(unit+L.UnitCoordinates+4);
                if(*(byte*)(unit+L.UnitMoved)==0)
                {
                    var t=LegalProfile.Start();
                    var movement=rt.InvokeInt(Engine.MovementMethod,0,unitArg,stateArg);
                    LastMovement=movement;
                    using var options=rt.Invoke(Engine.MoveOptions,0,stateArg,NativeArg.Coordinate(x,y),NativeArg.Int(Math.Max(movement,1)),unitArg);
                    LegalProfile.Stop("move_options",t);
                    var size=NativeLayout.Count(options.Pointer);
                    if(size>0)
                    {
                        var items=NativeLayout.Items(options.Pointer);
                        for(var k=0;k<size;k++)
                        {
                            var position=items+k*8;var tx=*(int*)position;var ty=*(int*)(position+4);
                            if(tx==x && ty==y) continue;
                            var move=moveClass.New(NativeArg.Byte(id),unitArg,NativeArg.Coordinate(tx,ty));
                            if(movement>=1 && !FullValidation) Trusted(move);else Candidate(move,"validate_move");
                        }
                    }
                }
                if(*(byte*)(unit+L.UnitAttacked)!=0) continue;
                var r=Math.Max(rt.InvokeInt(Engine.RangeMethod,0,unitArg,stateArg),1);
                for(var ty=Math.Max(0,y-r);ty<=Math.Min(height-1,y+r);ty++)
                    for(var tx=Math.Max(0,x-r);tx<=Math.Min(width-1,x+r);tx++)
                    {
                        var other=*(nint*)(tile[ty*width+tx]+L.TileUnit);
                        if(other==0 || *(byte*)(other+L.UnitOwner)==id) continue;
                        Candidate(attackClass.New(NativeArg.Byte(id),unitArg,NativeArg.Coordinate(tx,ty)),"validate_attack");
                    }
            }
            using var techs=rt.Invoke(Engine.UnlockableTech,Engine.Data.Pointer,playerArg,stateArg);
            var techCount=NativeLayout.Count(techs.Pointer);
            if(techCount>0)
            {
                var items=(nint*)NativeLayout.Items(techs.Pointer);var research=Engine.CommandClass("ResearchCommand");
                for(var i=0;i<techCount;i++)
                {
                    using var tech=new NativeObject(rt,items[i]);
                    Candidate(research.New(NativeArg.Byte(id),NativeArg.Int(tech.GetInt("idx"))),"validate_research");
                }
            }
            using var known=player.GetObject("knownPlayers");
            var diplomacy=Engine.Commands.Method("GetDiplomacyCommandsForOpponent",4);
            for(var i=0;i<NativeLayout.Count(known.Pointer);i++)
            {
                var opponent=((byte*)NativeLayout.Items(known.Pointer))[i];
                if(opponent==id || opponent==255) continue;
                using var list=rt.Invoke(diplomacy,0,stateArg,playerArg,NativeArg.Byte(opponent),noUi);
                AddList(list);
            }
            Candidate(Engine.CommandClass("EndTurnCommand").New(NativeArg.Byte(id)),"validate_endturn");
            // UI enumerators may share a command. Preserve stable first occurrence. Equal commands have equal
            // validity, so a repeat is dropped before it is validated.
            var unique=new HashSet<(nint,long,long,long,long)>();var serialized=new HashSet<string>();
            for(var i=0;i<candidates.Count;i++)
            {
                var (command,validated)=candidates[i];candidates[i]=default;
                var pointer=command.Pointer;var cls=rt.ObjectGetClass(pointer);var shape=Engine.Shape(cls);
                var fresh=shape.Size<=48 ? unique.Add(shape.Key(pointer,cls)):serialized.Add(Convert.ToBase64String(CommandBytes(command)));
                bool keep;
                if(!fresh || validated) keep=fresh;
                else
                {
                    var t=LegalProfile.Start();keep=Valid(pointer,error);
                    LegalProfile.Stop("validate_enumerated:"+Engine.Runtime.WrapClass(cls).Name,t,!keep);
                }
                if(keep && exploredOnly && shape.TileCoordinates(pointer,out var ox,out var oy,out var tx,out var ty))
                    keep=ExploredAt(ox,oy,id,tiles,width,height) && ExploredAt(tx,ty,id,tiles,width,height);
                if(keep) output.Add(command);else command.Dispose();
            }
            return new(output,this);
        }
        catch
        {
            foreach(var command in output) command.Dispose();
            foreach(var (command,_) in candidates) command?.Dispose();
            throw;
        }
    }
    bool ExploredAt(int x,int y,byte id,nint tiles,int width,int height) =>
        x<0 || y<0 || x>=width || y>=height || Explored(((nint*)tiles)[y*width+x],id);
}
