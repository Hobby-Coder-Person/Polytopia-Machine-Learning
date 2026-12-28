using System.Runtime.InteropServices;

namespace Polysharp.Native;

public sealed record MatchSettings(int Seed=1234,int Size=11,int MapPreset=3,int Mode=1,int Difficulty=1,
    int[]? Tribes=null,int HumanPlayers=1,int? TurnLimit=null,int? ScoreLimit=null);

/// <summary>The complete installed rules engine, driven directly from .NET with no Unity player.</summary>
public sealed unsafe class NativeEngine : IDisposable
{
    public NativeRuntime Runtime { get; }
    public int GameVersion { get; }
    public int DataVersion { get; }
    public NativeObject Data { get; }
    /// <summary>Rules versions this driver was checked against: 123 (2.17.3.16375) and 124 (2.18.0.16751).</summary>
    public static readonly int[] ValidatedVersions=[123,124];
    internal NativeClass SettingsClass, StateClass, Utils, AI, Triggers, Commands, UnitClass, ByteClass;
    readonly NativeClass playersList, randomClass, hashClass, generatorClass, memoryStream, binaryReader, binaryWriter;
    readonly nint createMatch, generateMap, tryGetPlayer;
    readonly Dictionary<string,NativeClass> commandClasses=new();
    internal readonly NativeLayout L;
    internal readonly NativeClass CommandBase, PathFinder, UnitStats;
    internal readonly nint ToByteArray, FromByteArray, TryGetTrigger, AiGetMove, AiEnd, ExecuteCommand, MovementMethod, RangeMethod,
        MoveOptions, UnlockableTech, ResourceVisible, UnitInvisible, TryGetWinner;
    internal readonly nint[] TileEnumerators=new nint[4];
    readonly Dictionary<nint,CommandShape> shapes=new();
    /// <summary>The game in Steam's default folder or a library at the root of a drive. The Python side
    /// (polysharp/locate.py) also reads Steam's own library list and passes the result as POLYTOPIA_DIR.</summary>
    static string DefaultGameDirectory()
    {
        const string game=@"steamapps\common\The Battle of Polytopia";
        var steam=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFilesX86),"Steam",game);
        var drives=Directory.GetLogicalDrives().SelectMany(d=>new[] { Path.Combine(d,"SteamLibrary",game),Path.Combine(d,"Steam",game) });
        return drives.Prepend(steam).FirstOrDefault(d=>File.Exists(Path.Combine(d,"GameAssembly.dll"))) ?? steam;
    }
    public NativeEngine(string? gameDirectory=null,string? dataDirectory=null)
    {
        gameDirectory ??= Environment.GetEnvironmentVariable("POLYTOPIA_DIR") ?? DefaultGameDirectory();
        dataDirectory=Path.GetFullPath(dataDirectory ?? "gamedata");
        Runtime=new NativeRuntime(gameDirectory);
        var version=Runtime.Class("VersionManager");
        using(var value=version.Call("get_GameVersion")) GameVersion=value.Int32;
        using(var value=version.Call("get_GameLogicDataVersion")) DataVersion=value.Int32;
        if(!ValidatedVersions.Contains(GameVersion) || DataVersion!=28) throw new NotSupportedException($"Validated targets are rules {string.Join("/",ValidatedVersions)} with data 28; installed engine reports {GameVersion}/{DataVersion}");
        Data=Runtime.Class("GameLogicData","Polytopia.Data").New();
        using(var ignored=Data.Call("Parse",NativeArg.String(File.ReadAllText(Path.Combine(dataDirectory,$"GameLogicData{DataVersion}.json"))))) { }
        var manager=Runtime.Class("PolytopiaDataManager");
        manager.SetStatic("currentVersion",Data);
        using(var table=manager.StaticObject("gameLogicDatas"))
            if (table.Pointer!=0) { using var ignored=table.Call("set_Item",NativeArg.Int(DataVersion),Data); }
        SettingsClass=Runtime.Class("GameSettings");StateClass=Runtime.Class("GameState");Utils=Runtime.Class("GameStateUtils");
        AI=Runtime.Class("AI");Triggers=Runtime.Class("CommandTriggerUtils");Commands=Runtime.Class("CommandUtils");
        UnitClass=Runtime.Class("UnitState");ByteClass=Runtime.Class("Byte","System","mscorlib.dll");
        randomClass=Runtime.Class("Random","System","mscorlib.dll");hashClass=Runtime.Class("XXHash");generatorClass=Runtime.Class("MapGenerator");
        memoryStream=Runtime.Class("MemoryStream","System.IO","mscorlib.dll");
        binaryReader=Runtime.Class("BinaryReader","System.IO","mscorlib.dll");binaryWriter=Runtime.Class("BinaryWriter","System.IO","mscorlib.dll");
        createMatch=Utils.Method("CreateLocalGame",4);
        playersList=Runtime.ClassOfType(Runtime.ParameterType(createMatch,3));
        generateMap=generatorClass.Method("GenerateWithSeed",4);
        tryGetPlayer=StateClass.Method("TryGetPlayer",2,"Byte",null);
        AI.SetStatic("isEnabled",NativeArg.Bool(true));
        L=new NativeLayout(Runtime);
        CommandBase=Runtime.Class("CommandBase");PathFinder=Runtime.Class("PathFinder");
        UnitStats=Runtime.Class("UnitDataExtensions");
        ToByteArray=CommandBase.Method("ToByteArray",2);FromByteArray=CommandBase.Method("FromByteArray",3);
        TryGetTrigger=Triggers.Method("TryGetTriggerCommand",2);
        AiGetMove=AI.Method("GetMove",3);AiEnd=AI.Method("EndCommand",2);
        ExecuteCommand=Runtime.Class("ActionManager").Method("ExecuteCommand",2);
        MovementMethod=UnitStats.Method("GetMovement",2,"UnitState",null);RangeMethod=UnitStats.Method("GetRange",2,"UnitState",null);
        MoveOptions=PathFinder.Method("GetMoveOptions",4);
        UnlockableTech=Data.Class.Method("GetUnlockableTech",2);
        ResourceVisible=Data.Class.Method("IsResourceVisibleToPlayer",3);
        UnitInvisible=UnitClass.Method("IsInvisible",2,"GameState","Byte");
        TryGetWinner=StateClass.Method("TryGetWinner",1);
        string[] enumerators=["GetUnitActions","GetTrainableUnits","GetBuildableImprovements","GetImprovementAbilities"];
        for(var i=0;i<enumerators.Length;i++) TileEnumerators[i]=Commands.Method(enumerators[i],4);
    }
    /// <summary>Per-class field layout used to read command parameters as ML features.</summary>
    internal CommandShape Shape(nint commandClass)
    {
        if(shapes.TryGetValue(commandClass,out var shape)) return shape;
        return shapes[commandClass]=new CommandShape(Runtime.WrapClass(commandClass));
    }
    public NativeClass CommandClass(string name) => commandClasses.TryGetValue(name,out var cls) ? cls:commandClasses[name]=Runtime.Class(name);
    public NativeMatch NewMatch(MatchSettings? settings=null)
    {
        Runtime.CheckThread();
        settings ??=new();
        if(settings.Size<11 || settings.Size>30 || settings.MapPreset is <1 or >6 || settings.Mode is <1 or >6 || settings.Difficulty is <0 or >3)
            throw new ArgumentException("Use size 11..30, map preset 1..6, game mode 1..6 and difficulty 0..3");
        var tribes=settings.Tribes ?? [4,5];
        if (tribes.Length is <1 or >16 || tribes.Any(t => t is <2 or >17)) throw new ArgumentException("Use one to sixteen playable tribes (2..17)");
        if (settings.HumanPlayers<1 || settings.HumanPlayers>tribes.Length) throw new ArgumentException("At least one human slot is required by the original engine's terminal rules");
        using(var rng=randomClass.New(NativeArg.Int(settings.Seed & int.MaxValue))) Utils.SetStatic("utilityRng",rng);
        using var nativeSettings=SettingsClass.New();
        using(var ignored=nativeSettings.Call("ApplyGameTypeDefaults",NativeArg.Int(0),NativeArg.Int(settings.Mode))) { }
        using(var ignored=nativeSettings.Call("set_BaseGameMode",NativeArg.Int(settings.Mode))) { }
        using(var ignored=nativeSettings.Call("set_MapSize",NativeArg.Int(settings.Size))) { }
        using(var ignored=nativeSettings.Call("set_OpponentCount",NativeArg.Int(tribes.Length-1))) { }
        using(var ignored=nativeSettings.Call("set_Difficulty",NativeArg.Int(settings.Difficulty))) { }
        nativeSettings.Set("mapPreset",NativeArg.Int(settings.MapPreset));
        using(var ignored=nativeSettings.Call("set_GameName",NativeArg.String("polysharp"))) { }
        using var rules=nativeSettings.GetObject("rules");
        using(var ignored=rules.Call("LoadPreset",NativeArg.Int(settings.Mode))) { }
        if(settings.TurnLimit is { } limit) { using var ignored=rules.Call("set_TurnLimit",NativeArg.Int(limit)); }
        if(settings.ScoreLimit is { } score) { using var ignored=rules.Call("set_ScoreLimit",NativeArg.Int(score)); }
        using var handicap=SettingsClass.Call("HandicapFromDifficulty",NativeArg.Int(settings.Difficulty));
        var made=new List<NativeObject>();
        try
        {
            for(var i=0;i<tribes.Length;i++)
                made.Add(Utils.Call("CreateAIOpponent",NativeArg.Int(i+1),NativeArg.Int(tribes[i]),NativeArg.Int(handicap.Int32),NativeArg.Int(0),NativeArg.Int(0)));
            using var opponents=playersList.New();
            foreach(var opponent in made.Skip(1)) { using var ignored=opponents.Call("Add",opponent); }
            var state=Runtime.Invoke(createMatch,0,NativeArg.Int(GameVersion),nativeSettings,made[0],opponents);
            try
            {
                using(var ignored=state.Call("set_Seed",NativeArg.Int(settings.Seed & int.MaxValue))) { }
                using(var ignored=state.Call("set_VillageNameSeed",NativeArg.Int(settings.Seed & int.MaxValue))) { }
                using(var hash=hashClass.New(NativeArg.Int(settings.Seed & int.MaxValue))) state.Set("randomHash",hash);
                using(var hash=hashClass.New(NativeArg.Int(settings.Seed & int.MaxValue))) state.Set("villageNameHash",hash);
                using var generator=generatorClass.New();
                using var generatorSettings=nativeSettings.Call("GetMapGeneratorSettings");
                using(var ignored=Runtime.Invoke(generateMap,generator.Pointer,NativeArg.Int(settings.Seed & int.MaxValue),state,generatorSettings,NativeArg.Ref(0))) { }
                var match=new NativeMatch(this,state);
                match.SpawnStartingUnits();
                using var playerStates=state.Call("get_PlayerStates");
                using var count=playerStates.Call("get_Count");
                for(var i=0;i<count.Int32;i++)
                {
                    using var player=playerStates.Call("get_Item",NativeArg.Int(i));
                    if(player.GetByte("<Id>k__BackingField")==255) continue;
                    using var ignored=player.Call("set_AutoPlay",NativeArg.Bool(i>=settings.HumanPlayers));
                }
                return match;
            }
            catch { state.Dispose();throw; }
        }
        finally { foreach(var player in made) player.Dispose(); }
    }
    internal NativeObject Player(NativeObject state,byte id)
    {
        var result=NativeArg.Out();
        using var found=state.Call(tryGetPlayer,NativeArg.Byte(id),result);
        if (!found.Bool) throw new ArgumentException($"Unknown player {id}");
        return new(Runtime,result.PointerValue);
    }
    internal byte[] Serialize(NativeObject state)
    {
        using var stream=memoryStream.New();
        using var writer=binaryWriter.New(stream);
        using(var ignored=state.Call("Serialize",writer,NativeArg.Int(GameVersion))) { }
        using(var ignored=writer.Call("Flush")) { }
        using var array=stream.Call("ToArray");
        return Runtime.ReadBytes(array.Pointer);
    }
    public NativeMatch Load(byte[] bytes)
    {
        using var array=Runtime.Array(ByteClass,bytes);
        using var stream=memoryStream.Allocate();
        using(var ignored=stream.Call(memoryStream.Method(".ctor",1,"Byte[]"),array)) { }
        using var reader=binaryReader.New(stream);
        var state=StateClass.New();
        try
        {
            using(var ignored=state.Call("Deserialize",reader,NativeArg.Int(GameVersion))) { }
            return new(this,state);
        }
        catch { state.Dispose();throw; }
    }
    public void Dispose() => Data.Dispose();
}

public sealed record StepResult(bool Ok,string? Error);

public sealed unsafe partial class NativeMatch : IDisposable
{
    public NativeEngine Engine { get; }
    public NativeObject State { get; }
    NativeObject manager;
    internal NativeMatch(NativeEngine engine,NativeObject state)
    {
        Engine=engine;State=state;
        manager=engine.Runtime.Class("ActionManager").New(state);
    }
    public int Turn => (int)*(uint*)(State.Pointer+Engine.L.StateTurn);
    public int Phase => *(int*)(State.Pointer+Engine.L.StatePhase);
    public bool IsOver => Phase==4;
    public byte ActivePlayer
    {
        get
        {
            var state=State.Pointer;var list=*(nint*)(state+Engine.L.StatePlayers);var index=*(byte*)(state+Engine.L.StatePlayerIndex);
            if(index>=NativeLayout.Count(list)) throw new InvalidOperationException("Current player index is outside the player list");
            return *(byte*)(((nint*)NativeLayout.Items(list))[index]+Engine.L.PlayerId);
        }
    }
    /// <summary>The map's tile array and width. Valid while the state is alive and no command executes.</summary>
    internal (nint Tiles,int Count,int Width) MapTiles()
    {
        var map=*(nint*)(State.Pointer+Engine.L.StateMap);var tiles=*(nint*)(map+Engine.L.MapTiles);
        return (tiles+NativeLayout.ArrayData,Engine.Runtime.ArrayLength(tiles),*(ushort*)(map+Engine.L.MapWidth));
    }
    public NativeObject Player(byte id) => Engine.Player(State,id);
    public StepResult Start() { using var command=Engine.CommandClass("StartMatchCommand").New(NativeArg.Byte(1));return Execute(command); }
    public StepResult Execute(NativeObject command)
    {
        var error=NativeArg.Out();
        var ok=Engine.Runtime.InvokeBool(Engine.ExecuteCommand,manager.Pointer,command,error);
        return new(ok,Engine.Runtime.ReadString(error.PointerValue));
    }
    public StepResult IsValid(NativeObject command)
    {
        var error=NativeArg.Out();
        var ok=Valid(command.Pointer,error);
        return new(ok,Engine.Runtime.ReadString(error.PointerValue));
    }
    internal bool Valid(nint command,NativeArg? error=null)
    {
        var method=Engine.Runtime.WrapClass(Engine.Runtime.ObjectGetClass(command)).Method("IsValid",2);
        return Engine.Runtime.InvokeBool(method,command,NativeArg.Ref(State.Pointer),error ?? NativeArg.Out());
    }
    public StepResult EndTurn(byte? id=null)
    {
        using var command=Engine.CommandClass("EndTurnCommand").New(NativeArg.Byte(id ?? ActivePlayer));
        return Execute(command);
    }
    public NativeObject? TriggerCommand()
    {
        var command=NativeArg.Out();
        var found=Engine.Runtime.InvokeBool(Engine.TryGetTrigger,0,State,command);
        return found && command.PointerValue!=0 ? new(Engine.Runtime,command.PointerValue):null;
    }
    public NativeObject? AiCommand()
    {
        using var trigger=TriggerCommand();
        if (trigger is not null) return new(Engine.Runtime,trigger.Pointer);
        using var player=Player(ActivePlayer);
        var move=Engine.Runtime.Invoke(Engine.AiGetMove,0,State,player,NativeArg.Int(0));
        if (move.Pointer!=0) return move;
        move.Dispose();
        var end=Engine.Runtime.Invoke(Engine.AiEnd,0,State,player);
        if(end.Pointer!=0) return end;
        end.Dispose();return null;
    }
    public StepResult StepAi()
    {
        if (ActivePlayer==255) return EndTurn();
        using var command=AiCommand();
        return command is null ? EndTurn():Execute(command);
    }
    public byte[] Serialize() => Engine.Serialize(State);
    public NativeMatch Clone() => Engine.Load(Serialize());
    public byte? Winner
    {
        get
        {
            var player=NativeArg.Out();
            var found=Engine.Runtime.InvokeBool(Engine.TryGetWinner,State.Pointer,player);
            if(!found || player.PointerValue==0) return null;
            return *(byte*)(player.PointerValue+Engine.L.PlayerId);
        }
    }
    internal void SpawnStartingUnits()
    {
        using var map=State.Call("get_Map");
        using var tiles=map.Call("get_Tiles");
        using var width=map.Call("get_Width");
        using var turn=State.Call("get_CurrentTurn");
        var count=Engine.Runtime.ArrayLength(tiles.Pointer);
        for(var i=0;i<count;i++)
        {
            var tile=((nint*)(tiles.Pointer+32))[i];
            var id=*(byte*)(tile+Engine.L.TileCapital);
            if(id==0 || id==255 || *(nint*)(tile+Engine.L.TileUnit)!=0) continue;
            using var player=Player(id);
            using var tribe=Engine.Data.Call("GetTribeData",NativeArg.Int(player.GetInt("tribe")));
            using var unitData=tribe.GetObject("startingUnit");
            if(unitData.Pointer==0) continue;
            var coordinate=NativeArg.Coordinate(i%width.Int32,i/width.Int32);
            using var unit=Engine.UnitClass.Call("Create",State,NativeArg.Byte(id),NativeArg.UInt((uint)turn.Int32),unitData,coordinate,coordinate);
            if(unit.GetInt("id")==0) { using var next=State.Call("GetNextUnitId");unit.Set("id",NativeArg.UInt((uint)next.Int32)); }
            *(nint*)(tile+Engine.L.TileUnit)=unit.Pointer;
        }
    }
    public void Dispose() { manager.Dispose();State.Dispose(); }
}
