using System.Text.Json;
using Polysharp.Core.Model;

namespace Polysharp.Core.Parity;

/// <summary>
/// Compares the engine's post-action state against the oracle's ground-truth
/// records (full tile records from the map_delta plus full player records),
/// producing named, field-level diff kinds suitable for aggregate reporting.
/// Schema-v2 fields are compared only when the truth record carries them, so
/// v1 traces keep their original semantics.
/// </summary>
public static class Differ
{
    public sealed class Diff
    {
        public string Kind;
        public string Detail;

        public Diff(string kind, string detail) { Kind = kind; Detail = detail; }

        public override string ToString() => $"{Kind}: {Detail}";
    }

    /// <summary>
    /// Compare a tile against its ground-truth record. The record is complete
    /// (absent unit/improvement means none), so this is a full comparison.
    /// Fields listed in <paramref name="ignore"/> (property paths) are skipped.
    /// </summary>
    public static List<Diff> CompareTile(TileData tile, JsonElement record, HashSet<string>? ignore = null)
    {
        var diffs = new List<Diff>();
        var at = $"@({tile.X},{tile.Y})";

        void Check(string path, string kind, object? mine, JsonElement truth)
        {
            if (ignore?.Contains(path) == true) return;
            if (!JsonEqual(truth, mine, out var truthText))
                diffs.Add(new Diff(kind, $"{path} {at}: mine={Describe(mine)} truth={truthText}"));
        }

        void CheckOpt(string prop, string kind, object? mine)
        {
            if (record.TryGetProperty(prop, out var v)) Check(prop, kind, mine, v);
        }

        void CheckList(JsonElement owner, string prop, string path, string kind, List<int> mine)
        {
            if (!owner.TryGetProperty(prop, out var v) || v.ValueKind != JsonValueKind.Array) return;
            if (ignore?.Contains(path) == true) return;
            var truth = v.EnumerateArray().Select(x => x.GetInt32()).ToList();
            if (!truth.SequenceEqual(mine))
                diffs.Add(new Diff(kind, $"{path} {at}: mine=[{string.Join(',', mine)}] truth=[{string.Join(',', truth)}]"));
        }

        Check("terrain", "tile_terrain", tile.Terrain, record.GetProperty("terrain"));
        Check("climate", "tile_climate", tile.Climate, record.GetProperty("climate"));
        Check("altitude", "tile_altitude", tile.Altitude, record.GetProperty("altitude"));
        Check("owner", "tile_owner", tile.Owner, record.GetProperty("owner"));
        Check("road", "tile_road", tile.Road, record.GetProperty("road"));
        Check("water_route", "route", tile.WaterRoute, record.GetProperty("water_route"));
        CheckOpt("had_route", "had_route", tile.HadRoute);
        CheckList(record, "explored_by", "explored_by", "tile_explored", tile.ExploredBy);
        CheckList(record, "tile_effects", "tile_effects", "tile_effects", tile.Effects);
        Check("capital_of", "tile_capital_of", tile.CapitalOf, record.GetProperty("capital_of"));

        string? RulingText(WorldCoordinates? c) => c is { } rc3 ? $"{rc3.X},{rc3.Y}" : null;
        string? rulingTruth = null;
        if (record.TryGetProperty("ruling_city", out var rcT) && rcT.ValueKind == JsonValueKind.Object)
            rulingTruth = $"{rcT.GetProperty("x").GetInt32()},{rcT.GetProperty("y").GetInt32()}";
        var rulingMine = RulingText(tile.RulingCity);
        if (rulingMine != rulingTruth)
            diffs.Add(new Diff("tile_ruling_city", $"ruling_city {at}: mine={rulingMine ?? "<null>"} truth={rulingTruth ?? "<null>"}"));

        Check("resource", "tile_resource", tile.Resource, record.GetProperty("resource"));

        // Improvement
        if (record.TryGetProperty("improvement_details", out var impEl) && impEl.ValueKind == JsonValueKind.Object)
        {
            if (tile.Improvement == null)
            {
                diffs.Add(new Diff("impr_missing", $"improvement {at}: mine=<none> truth={impEl.GetRawText()}"));
            }
            else
            {
                var imp = tile.Improvement;
                CheckImp("type", imp.Type);
                CheckImp("level", imp.Level);
                CheckImp("growth", imp.Growth);
                CheckImp("xp", imp.Xp);
                CheckImp("production", imp.Production);
                CheckImp("base_score", imp.BaseScore);
                CheckImp("border_size", imp.BorderSize);
                CheckImp("founded_turn", imp.FoundedTurn);
                CheckImp("founder", imp.Founder);
                CheckImp("owner", imp.Owner);
                CheckImp("upgrade", imp.Upgrade);
                CheckImp("connected_to_capital_of_player", imp.ConnectedToCapitalOfPlayer);
                CheckList(impEl, "rewards", "improvement_details.rewards", "impr_rewards", imp.Rewards);
                CheckList(impEl, "effects", "improvement_details.effects", "impr_effects", imp.Effects);
            }
        }
        else if (tile.Improvement != null)
        {
            diffs.Add(new Diff("impr_unexpected", $"improvement {at}: mine=type {tile.Improvement.Type} truth=<none>"));
        }

        // Unit
        if (record.TryGetProperty("unit_details", out var unitEl) && unitEl.ValueKind == JsonValueKind.Object)
        {
            if (tile.Unit == null)
                diffs.Add(new Diff("unit_missing", $"unit {at}: mine=<none> truth={unitEl.GetRawText()}"));
            else
                CompareUnit(tile.Unit, unitEl, "unit_details", "unit_");
        }
        else if (tile.Unit != null)
        {
            diffs.Add(new Diff("unit_unexpected", $"unit {at}: mine=id {tile.Unit.Id} type {tile.Unit.Type} truth=<none>"));
        }

        return diffs;

        void CheckImp(string prop, int mine) =>
            Check($"improvement_details.{prop}", "impr_" + prop, mine, impEl.GetProperty(prop));

        // A carrier's passenger is compared with the same rules, under the
        // "passenger_" kind prefix so its failures are reported separately.
        void CompareUnit(UnitState unit, JsonElement el, string path, string kindPrefix)
        {
            void CheckUnit(string prop, object mine)
            {
                if (!el.TryGetProperty(prop, out var truthEl)) return;
                if (ignore?.Contains($"unit_details.{prop}") == true) return;
                if (!JsonEqual(truthEl, mine, out var truthText))
                    diffs.Add(new Diff(kindPrefix + prop.Replace("unit_id_native", "id"),
                        $"{path}.{prop} {at}: mine={Describe(mine)} truth={truthText}"));
            }

            void CheckCoords(string prop, WorldCoordinates mine)
            {
                if (!el.TryGetProperty(prop, out var v) || v.ValueKind != JsonValueKind.Object) return;
                var truth = new WorldCoordinates(v.GetProperty("x").GetInt32(), v.GetProperty("y").GetInt32());
                if (truth != mine)
                    diffs.Add(new Diff(kindPrefix + prop,
                        $"{path}.{prop} {at}: mine={mine.X},{mine.Y} truth={truth.X},{truth.Y}"));
            }

            CheckUnit("unit_id_native", unit.Id);
            CheckUnit("owner", unit.Owner);
            CheckUnit("unit_type", unit.Type);
            CheckUnit("hp", unit.Hp);
            CheckUnit("promotion_level", unit.PromotionLevel);
            CheckUnit("is_veteran", unit.IsVeteran);
            CheckUnit("xp", unit.Xp);
            CheckUnit("moved", unit.Moved);
            CheckUnit("attacked", unit.Attacked);
            CheckUnit("created_turn", unit.CreatedTurn);
            CheckUnit("direction", unit.Direction);
            CheckUnit("x", unit.X);
            CheckUnit("y", unit.Y);
            CheckCoords("home", unit.Home);
            CheckCoords("prev_end", unit.PrevEnd);
            CheckUnit("leader", unit.Leader);
            CheckUnit("follower", unit.Follower);
            CheckUnit("temp_explorer", unit.TempExplorer);
            CheckList(el, "effects", $"{path}.effects", kindPrefix + "effects", unit.Effects);

            if (el.TryGetProperty("passenger", out var pEl))
            {
                if (pEl.ValueKind == JsonValueKind.Object)
                {
                    if (unit.Passenger == null)
                        diffs.Add(new Diff("passenger_missing", $"{path}.passenger {at}: mine=<none> truth={pEl.GetRawText()}"));
                    else
                        CompareUnit(unit.Passenger, pEl, path + ".passenger", "passenger_");
                }
                else if (unit.Passenger != null)
                {
                    diffs.Add(new Diff("passenger_unexpected", $"{path}.passenger {at}: mine=id {unit.Passenger.Id} truth=<none>"));
                }
            }
        }
    }

    public static List<Diff> ComparePlayer(PlayerState player, JsonElement record)
    {
        var diffs = new List<Diff>();

        void Check(string prop, string kind, int mine)
        {
            if (!record.TryGetProperty(prop, out var v)) return;
            var truth = v.GetInt32();
            if (mine != truth) diffs.Add(new Diff(kind, $"players[{player.Id}].{prop}: mine={mine} truth={truth}"));
        }

        void CheckBool(string prop, string kind, bool mine)
        {
            var truth = record.GetProperty(prop).GetBoolean();
            if (mine != truth) diffs.Add(new Diff(kind, $"players[{player.Id}].{prop}: mine={mine} truth={truth}"));
        }

        void CheckSet(string prop, string kind, List<int> mine)
        {
            if (!record.TryGetProperty(prop, out var v) || v.ValueKind != JsonValueKind.Array) return;
            var truth = new HashSet<int>(v.EnumerateArray().Select(t => t.GetInt32()));
            if (!truth.SetEquals(mine))
                diffs.Add(new Diff(kind, $"players[{player.Id}].{prop}: mine=[{string.Join(',', mine)}] truth=[{string.Join(',', truth)}]"));
        }

        Check("stars", "player_stars", player.Stars);
        Check("handicap", "player_handicap", player.Handicap);
        if(record.TryGetProperty("start_pos",out var start) && start.ValueKind==JsonValueKind.Object)
        {
            var truth=new WorldCoordinates(start.GetProperty("x").GetInt32(),start.GetProperty("y").GetInt32());
            if(player.StartPos!=truth) diffs.Add(new Diff("player_start_pos",$"players[{player.Id}].start_pos: mine={player.StartPos} truth={truth}"));
        }
        Check("score", "player_score", player.Score);
        Check("tribe_id", "player_tribe", player.TribeId);
        Check("cities", "player_cities", player.Cities);
        Check("kills", "player_kills", player.Kills);
        Check("casualties", "player_casualties", player.Casualties);
        Check("resigned_turn", "player_resigned", player.ResignedTurn);
        Check("killed_turn", "player_killed", player.KilledTurn);
        CheckBool("auto_play", "player_autoplay", player.AutoPlay);
        CheckSet("unlocked_technologies", "player_techs", player.UnlockedTechnologies);
        Check("end_score", "player_end_score", player.EndScore);
        Check("wipe_outs", "player_wipe_outs", player.WipeOuts);
        Check("killer_id", "player_killer_id", player.KillerId);
        CheckSet("known_players", "player_known_players", player.KnownPlayers);
        CheckSet("built_unique_improvements", "player_unique_improvements", player.BuiltUniqueImprovements);
        if(record.TryGetProperty("messages",out var messages))
        {
            var truth=messages.EnumerateArray().Select(m=>new DiplomacyMessage(m.GetProperty("Type_Native").GetInt32(),m.GetProperty("Sender").GetInt32()));
            if(!player.Messages.SequenceEqual(truth)) diffs.Add(new Diff("player_messages",$"players[{player.Id}].messages differ"));
        }
        if (record.TryGetProperty("relations", out var relations))
        {
            var truth = relations.EnumerateObject().ToDictionary(r => int.Parse(r.Name), r => IO.TraceStateIO.LoadRelation(r.Value));
            foreach (var id in player.Relations.Keys.Union(truth.Keys))
                if ((player.Relations.GetValueOrDefault(id) ?? new DiplomacyRelation()) != (truth.GetValueOrDefault(id) ?? new DiplomacyRelation()))
                    diffs.Add(new Diff("player_relations", $"players[{player.Id}].relations[{id}]: mine={player.Relations.GetValueOrDefault(id)} truth={truth.GetValueOrDefault(id)}"));
        }

        return diffs;
    }

    /// <summary>
    /// Compare two in-memory tiles field by field (used for tiles outside the
    /// engine's delta, which must be unchanged). Returns the first differing
    /// field's name, or null when equal. Schema-v2 fields are compared only when
    /// <paramref name="v2"/> is set, since a v1 truth mirror never carries them.
    /// </summary>
    public static string? FirstTileDifference(TileData mine, TileData truth, bool v2)
    {
        if (mine.Terrain != truth.Terrain) return "terrain";
        if (mine.Climate != truth.Climate) return "climate";
        if (mine.Altitude != truth.Altitude) return "altitude";
        if (mine.Owner != truth.Owner) return "owner";
        if (mine.Road != truth.Road) return "road";
        if (mine.WaterRoute != truth.WaterRoute) return "water_route";
        if (mine.CapitalOf != truth.CapitalOf) return "capital_of";
        if (mine.RulingCity != truth.RulingCity) return "ruling_city";
        if (mine.Resource != truth.Resource) return "resource";
        if (v2)
        {
            if (mine.HadRoute != truth.HadRoute) return "had_route";
            if (!mine.ExploredBy.SequenceEqual(truth.ExploredBy)) return "explored_by";
            if (!mine.Effects.SequenceEqual(truth.Effects)) return "tile_effects";
        }
        if ((mine.Improvement == null) != (truth.Improvement == null)) return "improvement";
        if (mine.Improvement is { } mi && truth.Improvement is { } ti)
        {
            if (mi.Type != ti.Type || mi.Level != ti.Level || mi.Growth != ti.Growth || mi.Xp != ti.Xp
                || mi.Production != ti.Production || mi.BaseScore != ti.BaseScore || mi.BorderSize != ti.BorderSize
                || mi.FoundedTurn != ti.FoundedTurn || mi.Founder != ti.Founder || mi.Owner != ti.Owner
                || mi.Upgrade != ti.Upgrade || mi.ConnectedToCapitalOfPlayer != ti.ConnectedToCapitalOfPlayer)
                return "improvement";
            if (v2 && (!mi.Rewards.SequenceEqual(ti.Rewards) || !mi.Effects.SequenceEqual(ti.Effects)))
                return "improvement";
        }
        return FirstUnitDifference(mine.Unit, truth.Unit, v2);
    }

    private static string? FirstUnitDifference(UnitState? mine, UnitState? truth, bool v2)
    {
        if ((mine == null) != (truth == null)) return "unit";
        if (mine == null || truth == null) return null;
        if (mine.Id != truth.Id || mine.Owner != truth.Owner || mine.Type != truth.Type || mine.Hp != truth.Hp
            || mine.PromotionLevel != truth.PromotionLevel || mine.Xp != truth.Xp || mine.Moved != truth.Moved
            || mine.Attacked != truth.Attacked || mine.CreatedTurn != truth.CreatedTurn
            || mine.X != truth.X || mine.Y != truth.Y)
            return "unit";
        if (!v2) return null;
        if (mine.Home != truth.Home || mine.PrevEnd != truth.PrevEnd || mine.Leader != truth.Leader
            || mine.Follower != truth.Follower || mine.TempExplorer != truth.TempExplorer
            || !mine.Effects.SequenceEqual(truth.Effects))
            return "unit";
        if (truth.DirectionKnown && mine.Direction != truth.Direction) return "unit_direction";
        return FirstUnitDifference(mine.Passenger, truth.Passenger, v2) is null ? null : "passenger";
    }

    private static string Describe(object? v) => v is bool b ? b.ToString().ToLowerInvariant() : v?.ToString() ?? "<null>";

    private static bool JsonEqual(JsonElement truth, object? mine, out string truthText)
    {
        truthText = truth.ValueKind switch
        {
            JsonValueKind.Number => truth.GetRawText(),
            JsonValueKind.True => "true",
            JsonValueKind.False => "false",
            JsonValueKind.Null => "<null>",
            JsonValueKind.String => $"\"{truth.GetString()}\"",
            _ => truth.GetRawText(),
        };

        if (truth.ValueKind == JsonValueKind.Number)
            return mine is int i && truth.GetInt32() == i;
        if (truth.ValueKind is JsonValueKind.True or JsonValueKind.False)
            return mine is bool b && b == (truth.ValueKind == JsonValueKind.True);
        if (truth.ValueKind == JsonValueKind.Null)
            return mine is null;
        return false;
    }
}
