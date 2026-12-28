namespace Polysharp.Native;

/// <summary>Plane-major ML features. These are a documented encoder, not the retail renderer.</summary>
/// <summary><see cref="Empire"/> describes the viewing player's own empire and the public standings, see
/// <see cref="NativeMatch.EmpireWidth"/>; it is empty from callers that did not ask for it.</summary>
public sealed record Observation(int Width,int Height,string[] Channels,float[] Planes,float[] Scalars)
{
    public float[] Empire { get; init; }=[];
}
public sealed record PlayerScore(byte Id,int Stars,int Score,int Cities,int Kills,int Casualties,int Tribe);

public sealed unsafe partial class NativeMatch
{
    public static readonly string[] ObservationChannels=["terrain","owner_self","owner_enemy","capital","road","route",
        "unit_self","unit_enemy","unit_type","unit_health","unit_ready","improvement","improvement_level","resource","visible",
        "climate","altitude","unit_effects","tile_effects","city_population","city_xp","city_production","unit_xp","passenger_type"];
    static bool ListContainsByte(nint list,byte value)
    {
        var size=NativeLayout.Count(list);if(size==0) return false;
        var items=(byte*)NativeLayout.Items(list);
        for(var i=0;i<size;i++) if(items[i]==value) return true;
        return false;
    }
    static int EffectMask(nint list)
    {
        var size=NativeLayout.Count(list);if(size==0) return 0;
        var items=(int*)NativeLayout.Items(list);var result=0;
        for(var i=0;i<size;i++) result|=1<<items[i];
        return result;
    }
    PlayerScore ScoreOf(nint player)
    {
        var L=Engine.L;
        return new(*(byte*)(player+L.PlayerId),*(int*)(player+L.PlayerCurrency),*(int*)(player+L.PlayerScore),*(int*)(player+L.PlayerCities),
            *(int*)(player+L.PlayerKills),*(int*)(player+L.PlayerCasualties),*(int*)(player+L.PlayerTribe));
    }
    public IReadOnlyList<PlayerScore> Scores()
    {
        var list=*(nint*)(State.Pointer+Engine.L.StatePlayers);var count=NativeLayout.Count(list);
        var items=(nint*)NativeLayout.Items(list);var result=new List<PlayerScore>(count);
        for(var i=0;i<count;i++)
            if(*(byte*)(items[i]+Engine.L.PlayerId)!=255) result.Add(ScoreOf(items[i]));
        return result;
    }
    /// <summary>The score record of one player.</summary>
    public PlayerScore ScoreOf(byte id)
    {
        var list=*(nint*)(State.Pointer+Engine.L.StatePlayers);var count=NativeLayout.Count(list);
        var items=(nint*)NativeLayout.Items(list);
        for(var i=0;i<count;i++)
            if(*(byte*)(items[i]+Engine.L.PlayerId)==id && id!=255) return ScoreOf(items[i]);
        throw new InvalidOperationException($"Unknown player {id}");
    }
    public Observation Observe(byte? playerId=null,bool omniscient=false,int legalActionCount=0)
    {
        var id=playerId ?? ActivePlayer;
        var (tiles,count,width)=MapTiles();
        var planes=new float[ObservationChannels.Length*count];
        Encode(id,omniscient,planes,tiles,count);
        var score=ScoreOf(id);
        return new(width,count/width,ObservationChannels,planes,[Turn/100f,score.Stars/50f,score.Score/10000f,legalActionCount/100f,Phase])
            { Empire=Empire(id,tiles,count) };
    }
    /// <summary>Columns of <see cref="Observation.Empire"/>: 16 standings, 64 own technologies (multi-hot by
    /// TechData.Type), 24 own tribe (one-hot by TribeType).</summary>
    public const int EmpireStandings=16, EmpireTechs=64, EmpireTribes=24, EmpireWidth=EmpireStandings+EmpireTechs+EmpireTribes;
    /// <summary>
    /// What a player reads off their own screens and the map shows only locally: the technologies they own, their
    /// tribe, their income, and where they stand. Scores and who is still alive are public in the game's statistics;
    /// opponents' city counts are given only for players already met (<c>knownPlayers</c>). Nothing under the fog enters.
    /// </summary>
    float[] Empire(byte id,nint tiles,int count)
    {
        var L=Engine.L;var result=new float[EmpireWidth];
        var list=*(nint*)(State.Pointer+L.StatePlayers);var players=NativeLayout.Count(list);
        var items=(nint*)NativeLayout.Items(list);nint me=0;
        for(var i=0;i<players;i++) if(*(byte*)(items[i]+L.PlayerId)==id) me=items[i];
        if(me==0) return result;
        var known=*(nint*)(me+L.PlayerKnown);
        var own=ScoreOf(me);int others=0,alive=0,met=0,ahead=0,best=0,bestCities=0,knownCities=0;
        for(var i=0;i<players;i++)
        {
            var other=*(byte*)(items[i]+L.PlayerId);if(other==id || other==255) continue;
            var o=ScoreOf(items[i]);others++;
            if(o.Cities>0) alive++;
            if(o.Score>own.Score) ahead++;
            best=Math.Max(best,o.Score);
            if(!ListContainsByte(known,other)) continue;
            met++;bestCities=Math.Max(bestCities,o.Cities);knownCities+=o.Cities;
        }
        float income=0;
        for(var i=0;i<count;i++)
        {
            var tile=((nint*)tiles)[i];if(*(byte*)(tile+L.TileOwner)!=id) continue;
            var improvement=*(nint*)(tile+L.TileImprovement);
            if(improvement==0 || *(int*)(improvement+L.ImprovementType)!=1) continue;
            income+=*(ushort*)(improvement+L.ImprovementLevel)+*(ushort*)(improvement+L.ImprovementProduction)+(*(byte*)(tile+L.TileCapital)==id ? 1:0);
        }
        var lead=own.Score-best;
        result[0]=others/8f;result[1]=alive/8f;result[2]=met/8f;result[3]=others==0 ? 0:(float)ahead/others;
        result[4]=lead/10000f;result[5]=MathF.Tanh(lead/1000f);result[6]=own.Score+best<=0 ? 0.5f:(float)own.Score/(own.Score+best);
        result[7]=own.Cities/10f;result[8]=bestCities/10f;result[9]=knownCities/20f;
        result[10]=own.Kills/20f;result[11]=own.Casualties/20f;result[12]=income/20f;
        var techs=*(nint*)(me+L.PlayerTech);var size=NativeLayout.Count(techs);
        if(size>0)
        {
            var types=(int*)NativeLayout.Items(techs);
            for(var i=0;i<size;i++) if((uint)types[i]<EmpireTechs) result[EmpireStandings+types[i]]=1;
            result[13]=size/25f;
        }
        if((uint)own.Tribe<EmpireTribes) result[EmpireStandings+EmpireTechs+own.Tribe]=1;
        return result;
    }
    void Encode(byte id,bool omniscient,float[] planes,nint tiles,int count)
    {
        var L=Engine.L;var rt=Engine.Runtime;
        void Set(int plane,int tile,float value) => planes[plane*count+tile]=value;
        using var viewer=Player(id);
        var stateArg=NativeArg.Ref(State.Pointer);var viewerArg=NativeArg.Ref(viewer.Pointer);var idArg=NativeArg.Byte(id);
        // Resource visibility depends only on the resource type within one state.
        Dictionary<int,bool>? resourceVisible=null;
        for(var i=0;i<count;i++)
        {
            var tile=((nint*)tiles)[i];
            if(!omniscient && !ListContainsByte(*(nint*)(tile+L.TileExplorers),id)) continue;
            Set(14,i,1);Set(0,i,*(int*)(tile+L.TileTerrain));
            var owner=*(byte*)(tile+L.TileOwner);Set(1,i,owner==id ? 1:0);Set(2,i,owner!=0 && owner!=id && owner!=255 ? 1:0);
            var capital=*(byte*)(tile+L.TileCapital);Set(3,i,capital==0 ? 0:capital==id ? 1:-1);
            Set(4,i,*(byte*)(tile+L.TileRoad));Set(5,i,*(byte*)(tile+L.TileRoute));
            Set(15,i,*(int*)(tile+L.TileClimate));Set(16,i,*(int*)(tile+L.TileAltitude));
            Set(18,i,EffectMask(*(nint*)(tile+L.TileEffects)));
            var improvement=*(nint*)(tile+L.TileImprovement);
            if(improvement!=0)
            {
                var type=*(int*)(improvement+L.ImprovementType);
                Set(11,i,type);Set(12,i,*(ushort*)(improvement+L.ImprovementLevel));
                if(type==1)
                {
                    Set(19,i,*(short*)(improvement+L.ImprovementPopulation));Set(20,i,*(short*)(improvement+L.ImprovementXp));
                    Set(21,i,*(ushort*)(improvement+L.ImprovementProduction));
                }
            }
            var resource=*(nint*)(tile+L.TileResource);
            if(resource!=0)
            {
                var type=*(int*)(resource+L.ResourceType);
                resourceVisible??=new();
                if(!resourceVisible.TryGetValue(type,out var visible))
                    resourceVisible[type]=visible=rt.InvokeBool(Engine.ResourceVisible,Engine.Data.Pointer,NativeArg.Int(type),viewerArg,stateArg);
                if(omniscient || visible) Set(13,i,type);
            }
            var unit=*(nint*)(tile+L.TileUnit);
            if(unit==0) continue;
            if(!omniscient && rt.InvokeBool(Engine.UnitInvisible,unit,stateArg,idArg)) continue;
            Set(*(byte*)(unit+L.UnitOwner)==id ? 6:7,i,1);
            Set(8,i,*(int*)(unit+L.UnitType));Set(9,i,*(ushort*)(unit+L.UnitHealth)/100f);
            Set(10,i,*(byte*)(unit+L.UnitMoved)!=0 && *(byte*)(unit+L.UnitAttacked)!=0 ? 0:1);
            Set(17,i,EffectMask(*(nint*)(unit+L.UnitEffects)));Set(22,i,*(ushort*)(unit+L.UnitXp));
            var passenger=*(nint*)(unit+L.UnitPassenger);if(passenger!=0) Set(23,i,*(int*)(passenger+L.UnitType));
        }
    }
}
