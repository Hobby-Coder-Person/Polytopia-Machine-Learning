namespace Polysharp.Core.Model;

/// <summary>A tile coordinate on the map grid.</summary>
public readonly record struct WorldCoordinates(int X, int Y);

/// <summary>A unit on the board. Fields mirror the oracle trace's unit_details record.</summary>
public sealed class UnitState
{
    public int Id;
    public int Owner;
    public int Type;
    public int Hp;
    public int PromotionLevel;
    public bool IsVeteran;
    public int Xp;
    public bool Moved;
    public bool Attacked;
    public int CreatedTurn;
    public int Direction;
    public bool DirectionKnown;
    public int X;
    public int Y;

    // Engine internals recorded by schema-v2 traces.
    /// <summary>The city the unit belongs to.</summary>
    public WorldCoordinates Home;
    /// <summary>Engine's previousTurnEndCoordinates.</summary>
    public WorldCoordinates PrevEnd;
    public int Leader;
    public int Follower;
    public bool TempExplorer;
    /// <summary>UnitEffect values (Frozen 0, Poisoned 1, Boosted 2, Invisible 3, …).</summary>
    public List<int> Effects { get; } = new();
    /// <summary>A carrier's embarked unit: a full UnitState held inside the carrier.</summary>
    public UnitState? Passenger;

    public UnitState Clone()
    {
        var u = new UnitState
        {
            Id = Id, Owner = Owner, Type = Type, Hp = Hp, PromotionLevel = PromotionLevel,
            IsVeteran = IsVeteran, Xp = Xp, Moved = Moved, Attacked = Attacked,
            CreatedTurn = CreatedTurn, Direction=Direction, DirectionKnown=DirectionKnown, X = X, Y = Y, Home = Home, PrevEnd = PrevEnd,
            Leader = Leader, Follower = Follower, TempExplorer = TempExplorer,
            Passenger = Passenger?.Clone(),
        };
        u.Effects.AddRange(Effects);
        return u;
    }

    public bool HasEffect(int effect) => Effects.Contains(effect);

    public void RemoveEffect(int effect) => Effects.RemoveAll(e => e == effect);

    /// <summary>Marks the unit as having consumed its turn (moved only; attacked is preserved).</summary>
    public void SetMoved() => Moved = true;
}

/// <summary>An improvement (or city) on a tile. Fields mirror improvement_details.</summary>
public sealed class ImprovementState
{
    public const int TypeCity = 1;
    public const int TypeEnchantAnimal = 30;

    public int Type;
    public int Level;
    public int Growth;
    public int Xp;
    public int Production;
    public int BaseScore;
    public int BorderSize;
    public int FoundedTurn;
    public int Founder;
    public int Owner;
    /// <summary>Stored as the engine stores it: an unsigned 16-bit counter (observed wrapping 0 → 65535 on level-up).</summary>
    public int Upgrade;
    public int ConnectedToCapitalOfPlayer;
    /// <summary>CityReward values chosen at each level-up.</summary>
    public List<int> Rewards { get; } = new();
    /// <summary>ImprovementEffect values (decomposing 0, robbed 1).</summary>
    public List<int> Effects { get; } = new();

    public ImprovementState Clone()
    {
        var i = new ImprovementState
        {
            Type = Type, Level = Level, Growth = Growth, Xp = Xp, Production = Production,
            BaseScore = BaseScore, BorderSize = BorderSize, FoundedTurn = FoundedTurn,
            Founder = Founder, Owner = Owner, Upgrade = Upgrade, ConnectedToCapitalOfPlayer = ConnectedToCapitalOfPlayer,
        };
        i.Rewards.AddRange(Rewards);
        i.Effects.AddRange(Effects);
        return i;
    }
}

/// <summary>A tile of the map. Fields mirror the trace's tile records (absent ⇒ null semantics).</summary>
public sealed class TileData
{
    public int X;
    public int Y;
    public int Terrain;
    public int Climate;
    public int? ContinentTribe;
    public int Altitude;
    public int Owner;
    public bool Road;
    public bool WaterRoute;
    /// <summary>Engine's hadRoute flag.</summary>
    public bool HadRoute;
    /// <summary>Player ids that have explored this tile, in engine order.</summary>
    public List<int> ExploredBy { get; } = new();
    /// <summary>TileData.EffectType values.</summary>
    public List<int> Effects { get; } = new();
    /// <summary>Player id whose capital this tile is, or null.</summary>
    public int? CapitalOf;
    /// <summary>Coordinates of the city ruling this tile, or null.</summary>
    public WorldCoordinates? RulingCity;
    /// <summary>Resource id on this tile, or null.</summary>
    public int? Resource;
    public ImprovementState? Improvement;
    public UnitState? Unit;
}

/// <summary>A player. Fields mirror the trace's player records.</summary>
public sealed record DiplomacyRelation(int State = 0, int LastAttackTurn = -100, int EmbassyLevel = 0,
    int LastPeaceBrokenTurn = -100, int FirstMeet = -100, int EmbassyBuildTurn = -100, int PreviousAttackTurn = -100);

public sealed class PlayerState
{
    public int Handicap=1;
    public List<DiplomacyMessage> Messages { get; }=new();
    public List<TaskState> Tasks { get; }=new();
    public const int NoPlayerId = 0;
    public const int NaturePlayerId = 255;

    public int Id;
    public int Stars;
    public int Score;
    public int TribeId;
    public int Cities;
    public int Kills;
    public int Casualties;
    public int ResignedTurn;
    public int KilledTurn;
    public bool AutoPlay;
    public WorldCoordinates StartPos;
    public List<int> UnlockedTechnologies { get; } = new();
    public int EndScore;
    public int WipeOuts;
    public int KillerId;
    public List<int> KnownPlayers { get; } = new();
    public List<int> BuiltUniqueImprovements { get; } = new();
    public bool RelationsKnown;
    public Dictionary<int, DiplomacyRelation> Relations { get; } = new();

    public PlayerState Clone()
    {
        var p = new PlayerState
        {
            Id = Id, Stars = Stars, Score = Score, TribeId = TribeId, Cities = Cities,
            Handicap=Handicap,
            Kills = Kills, Casualties = Casualties, ResignedTurn = ResignedTurn,
            KilledTurn = KilledTurn, AutoPlay = AutoPlay, StartPos = StartPos,
            EndScore = EndScore, WipeOuts = WipeOuts, KillerId = KillerId,
            RelationsKnown = RelationsKnown,
        };
        p.UnlockedTechnologies.AddRange(UnlockedTechnologies);
        p.KnownPlayers.AddRange(KnownPlayers);
        p.Messages.AddRange(Messages);
        p.Tasks.AddRange(Tasks.Select(t=>t with {}));
        p.BuiltUniqueImprovements.AddRange(BuiltUniqueImprovements);
        foreach (var relation in Relations) p.Relations[relation.Key] = relation.Value;
        return p;
    }
}

/// <summary>
/// The entire match state — the replay-facing counterpart of the shipped
/// engine's GameState. Schema-v2 traces record every piece of internal state
/// the action rules touch (CurrentUnitId, carrier passengers, unit homes and
/// effects), so none of it has to be inferred.
/// </summary>
public sealed class GameState
{
    public int RulesVersion = 124;
    /// <summary>Rules versions Core models: 123 (build 2.17.3.16375) and 124 (2.18.0.16751). They differ only in
    /// ExplodeCommand running CommandBase.Execute from 124; see docs/engine/game-update-2.18.md.</summary>
    public static readonly int[] SupportedRulesVersions = [123, 124];
    public int TurnLimit;
    public int ScoreLimit;
    public bool WinByCapital;
    public bool WinByExtermination;
    public int PlayerDeathCondition;
    public int GameMode=1;
    public int GameType;
    public List<Actions.GameAction> PendingActions { get; } = new();
    public List<PendingTrigger> PendingTriggers { get; } = new();
    public bool RoutesDirty;
    /// <summary>Attacks recorded since the forward simulator last looked: each pushes the two DestroyEmbassyActions
    /// of PlayerDiplomacyExtensions.ModifyDiplomacyRelationsFromAttack. Not cloned.</summary>
    public List<(int Attacker,int Defender)> AttacksToSettle { get; } = new();
    /// <summary>The latest MoveAction: unit, origin and sequence (a centipede tail that just moved grows a segment where it was).</summary>
    public int LastMoveUnit, LastMoveSequence = -1, LastMoveCommand = -1;
    /// <summary>Carriers that came out of a ruin with their passenger aboard (trained, not embarked): freezing
    /// one leaves its passenger unfrozen (fuzz_r3 g000475 seq 6903, 7345; 27 of 27 embarked carriers freeze it).
    /// Kept outside the tiles so a resync from the trace does not lose it.</summary>
    public HashSet<int> RuinCarriers { get; private set; } = new();
    public WorldCoordinates LastMoveFrom;
    public int Sequence;
    public int Turn;
    public int ActivePlayerId;
    public int Phase;
    public int Width;
    public int Height;
    public int WorldSeed;
    public int CurrentCommandIndex;

    public Dictionary<int, PlayerState> Players { get; } = new();
    public TileData[] Grid { get; set; } = Array.Empty<TileData>();

    /// <summary>The game-logic database this match plays with.</summary>
    public IO.GameLogicData? Data { get; set; }

    /// <summary>
    /// Engine's CurrentUnitId: the last unit id handed out. A new unit takes
    /// <see cref="NewUnitId"/> (pre-increment).
    /// </summary>
    public int CurrentUnitId;

    /// <summary>True when CurrentUnitId is recorded by the trace (schema v2) rather than estimated.</summary>
    public bool CurrentUnitIdKnown;

    public int NewUnitId() => ++CurrentUnitId;

    /// <summary>Embassies created by actions; older snapshots omit diplomacy.</summary>
    public Dictionary<int, HashSet<int>> Embassies { get; } = new();

    /// <summary>True when tiles carry explored_by (schema v2); v1 states treat every tile as explored.</summary>
    public bool FogKnown;

    public TileData Tile(WorldCoordinates c) => Grid[c.Y * Width + c.X];

    public bool InBounds(WorldCoordinates c) => c.X >= 0 && c.Y >= 0 && c.X < Width && c.Y < Height;

    public PlayerState? GetPlayer(int id) => Players.TryGetValue(id, out var p) ? p : null;

    public bool AreAllies(int player, int other) => player == other ||
        GetPlayer(player)?.Relations.GetValueOrDefault(other)?.State == 1;

    public DiplomacyRelation Relation(int player, int other) =>
        GetPlayer(player)?.Relations.GetValueOrDefault(other) ?? new DiplomacyRelation();

    /// <summary>The city improvement ruling from a tile, or null.</summary>
    public ImprovementState? GetCity(WorldCoordinates c) => Tile(c).Improvement;

    public UnitState? UnitAt(WorldCoordinates c) => Tile(c).Unit;

    public IEnumerable<UnitState> AllUnits()
    {
        foreach (var t in Grid)
            if (t.Unit != null)
                yield return t.Unit;
    }

    public GameState Clone()
    {
        var s = new GameState
        {
            Sequence = Sequence, Turn = Turn, ActivePlayerId = ActivePlayerId, Phase = Phase,
            Width = Width, Height = Height, WorldSeed = WorldSeed,
            CurrentCommandIndex = CurrentCommandIndex, CurrentUnitId = CurrentUnitId,
            CurrentUnitIdKnown = CurrentUnitIdKnown, FogKnown = FogKnown, Data = Data,
            RulesVersion = RulesVersion,
            TurnLimit=TurnLimit,
            ScoreLimit=ScoreLimit,WinByCapital=WinByCapital,WinByExtermination=WinByExtermination,
            PlayerDeathCondition=PlayerDeathCondition,GameMode=GameMode,GameType=GameType,
            RoutesDirty=RoutesDirty,
            LastMoveUnit=LastMoveUnit, LastMoveSequence=LastMoveSequence, LastMoveCommand=LastMoveCommand, LastMoveFrom=LastMoveFrom,
            RuinCarriers=new HashSet<int>(RuinCarriers),
        };
        s.PendingActions.AddRange(PendingActions.Select(a=>a.Copy()));
        s.PendingTriggers.AddRange(PendingTriggers);
        foreach(var pair in Embassies) s.Embassies[pair.Key]=new HashSet<int>(pair.Value);
        foreach (var p in Players.Values) s.Players[p.Id] = p.Clone();
        s.Grid = Grid.Select(t => t.Clone()).ToArray();
        return s;
    }
}

public sealed record PendingTrigger(int PlayerId,int OpponentId,int Type,WorldCoordinates Coordinates);
public sealed record DiplomacyMessage(int Type,int Sender);
public sealed record TaskState(string NativeType,bool IsStarted,bool IsCompleted,int Counter=0)
{
    public bool IsStarted {get;set;}=IsStarted;
    public bool IsCompleted {get;set;}=IsCompleted;
    public int Counter {get;set;}=Counter;
}

public static class TileExtensions
{
    public static TileData Clone(this TileData t)
    {
        var c = new TileData
        {
            X = t.X, Y = t.Y, Terrain = t.Terrain, Climate = t.Climate, ContinentTribe=t.ContinentTribe, Altitude = t.Altitude,
            Owner = t.Owner, Road = t.Road, WaterRoute = t.WaterRoute, HadRoute = t.HadRoute,
            CapitalOf = t.CapitalOf, RulingCity = t.RulingCity, Resource = t.Resource,
            Improvement = t.Improvement?.Clone(), Unit = t.Unit?.Clone(),
        };
        c.ExploredBy.AddRange(t.ExploredBy);
        c.Effects.AddRange(t.Effects);
        return c;
    }

    /// <summary>Chebyshev distance — the territory-ring metric used by city borders.</summary>
    public static int DistanceChebyshev(this TileData t, WorldCoordinates c) =>
        Math.Max(Math.Abs(t.X - c.X), Math.Abs(t.Y - c.Y));
}
