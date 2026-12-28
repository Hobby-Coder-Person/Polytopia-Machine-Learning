namespace Polysharp.Native;

/// <summary>
/// Field offsets of the installed engine's state objects, resolved by name once at startup.
/// Hot paths read these directly instead of invoking auto-property getters.
/// </summary>
internal sealed class NativeLayout
{
    // IL2CPP List&lt;T&gt;: items array at 16, size at 24; array elements start at 32.
    public const int ListItems=16, ListSize=24, ArrayData=32;
    public readonly int StateTurn, StatePlayerIndex, StatePhase, StateMap, StatePlayers;
    public readonly int MapWidth, MapTiles;
    public readonly int PlayerId, PlayerCurrency, PlayerScore, PlayerCities, PlayerKills, PlayerCasualties, PlayerTribe, PlayerKnown, PlayerTech;
    public readonly int TileTerrain, TileClimate, TileEffects, TileAltitude, TileOwner, TileCapital, TileExplorers,
        TileImprovement, TileResource, TileUnit, TileRoad, TileRoute;
    public readonly int UnitOwner, UnitType, UnitCoordinates, UnitHealth, UnitXp, UnitMoved, UnitAttacked, UnitEffects, UnitPassenger;
    public readonly int ImprovementType, ImprovementLevel, ImprovementPopulation, ImprovementXp, ImprovementProduction;
    public readonly int ResourceType;

    public NativeLayout(NativeRuntime runtime)
    {
        var state=runtime.Class("GameState");
        StateTurn=state.Offset("<CurrentTurn>k__BackingField");StatePlayerIndex=state.Offset("<CurrentPlayerIndex>k__BackingField");
        StatePhase=state.Offset("<CurrentState>k__BackingField");StateMap=state.Offset("<Map>k__BackingField");
        StatePlayers=state.Offset("<PlayerStates>k__BackingField");
        var map=runtime.Class("MapData");MapWidth=map.Offset("width");MapTiles=map.Offset("tiles");
        var player=runtime.Class("PlayerState");
        PlayerId=player.Offset("<Id>k__BackingField");PlayerCurrency=player.Offset("currency");PlayerScore=player.Offset("score");
        PlayerCities=player.Offset("cities");PlayerKills=player.Offset("kills");PlayerCasualties=player.Offset("casualities");
        PlayerTribe=player.Offset("tribe");PlayerKnown=player.Offset("knownPlayers");
        PlayerTech=player.Offset("availableTech");
        var tile=runtime.Class("TileData");
        TileTerrain=tile.Offset("terrain");TileClimate=tile.Offset("climate");TileEffects=tile.Offset("effects");
        TileAltitude=tile.Offset("altitude");TileOwner=tile.Offset("owner");TileCapital=tile.Offset("capitalOf");
        TileExplorers=tile.Offset("explorers");TileImprovement=tile.Offset("improvement");TileResource=tile.Offset("resource");
        TileUnit=tile.Offset("<unit>k__BackingField");TileRoad=tile.Offset("hasRoad");TileRoute=tile.Offset("hasRoute");
        var unit=runtime.Class("UnitState");
        UnitOwner=unit.Offset("owner");UnitType=unit.Offset("type");UnitCoordinates=unit.Offset("coordinates");
        UnitHealth=unit.Offset("health");UnitXp=unit.Offset("xp");UnitMoved=unit.Offset("moved");UnitAttacked=unit.Offset("attacked");
        UnitEffects=unit.Offset("effects");UnitPassenger=unit.Offset("passengerUnit");
        var improvement=runtime.Class("ImprovementState");
        ImprovementType=improvement.Offset("type");ImprovementLevel=improvement.Offset("level");
        ImprovementPopulation=improvement.Offset("population");ImprovementXp=improvement.Offset("xp");
        ImprovementProduction=improvement.Offset("production");
        ResourceType=runtime.Class("ResourceState").Offset("type");
    }

    public static unsafe int Count(nint list) => list==0 ? 0:*(int*)(list+ListSize);
    public static unsafe nint Items(nint list) => *(nint*)(list+ListItems)+ArrayData;
}
