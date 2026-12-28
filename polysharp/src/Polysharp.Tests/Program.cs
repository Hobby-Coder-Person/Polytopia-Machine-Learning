using System.Text.Json;
using Polysharp.Core.Actions;
using Polysharp.Core.IO;
using Polysharp.Core.Model;
using Polysharp.Core.Parity;
using Polysharp.Core.Rules;
using Polysharp.Core.Rng;

try { return RunChecks(); }
catch (Exception ex) { Console.Error.WriteLine(ex.Message); return 1; }

// Probe answers live in reports/, or in the parity investigation's archive since 7 October.
static string Probe(string name) =>
    File.Exists(Path.Combine("reports", name)) ? Path.Combine("reports", name)
        : Path.Combine("reports", "archive", "2026-10_parity_investigation", name);

static int RunChecks()
{
// Run from the repository root. Expected values come from public engine probes,
// not from reimplementing the same formulas inside the test harness.
var data = GameLogicData.Load("gamedata/GameLogicData28.json");
var checks = 0;
void Equal(int actual, int expected, string name)
{
    checks++;
    if (actual != expected) throw new Exception($"{name}: got {actual}, expected {expected}");
}
GameState State(int width = 30) => new()
{
    Data = data, Width = width, Height = width,
    Grid = Enumerable.Range(0, width * width).Select(i => new TileData { X = i % width, Y = i / width }).ToArray(),
};

using (var corpus = JsonDocument.Parse(File.ReadAllText(Probe("combat_probe_g3.json"))))
    foreach (var row in corpus.RootElement.EnumerateArray())
    {
        var s = State();
        var at = TraceStateIO.LoadTile(row.GetProperty("attacker_tile"));
        var dt = TraceStateIO.LoadTile(row.GetProperty("defender_tile"));
        s.Grid[at.Y * s.Width + at.X] = at;
        s.Grid[dt.Y * s.Width + dt.X] = dt;
        foreach (var p in row.GetProperty("players").EnumerateArray())
        {
            var player = TraceStateIO.LoadPlayer(p);
            s.Players[player.Id] = player;
        }
        var seq = row.GetProperty("seq").GetInt32();
        Equal(Combat.AttackDamage(s, at.Unit!, dt.Unit!), row.GetProperty("battle")[0].GetInt32(), $"damage s{seq}");
        Equal(Combat.MaxHealth(s, dt.Unit!), row.GetProperty("stats")[1][2].GetInt32(), $"max health s{seq}");
        Equal(Combat.DefenceBonus(s, dt.Unit!), row.GetProperty("stats")[1][3].GetInt32(), $"defence bonus s{seq}");
    }

using (var probe = JsonDocument.Parse(File.ReadAllText(Probe("economy_probe.json"))))
{
    foreach (var row in probe.RootElement.GetProperty("research").EnumerateArray())
    {
        var s = State();
        var p = new PlayerState { Id = 1, Cities = row.GetProperty("cities").GetInt32() };
        if (row.GetProperty("literacy").GetBoolean()) p.UnlockedTechnologies.Add(22);
        s.Players[1] = p;
        var tech = row.GetProperty("tier").GetInt32() switch { 1 => 6, 2 => 7, _ => 3 };
        Equal(Economy.ResearchCost(s, 1, tech), row.GetProperty("cost").GetInt32(), $"research price {row}");
    }
    foreach (var row in probe.RootElement.GetProperty("embassy").EnumerateArray())
        Equal(Economy.EmbassyCost(row.GetProperty("count").GetInt32()), row.GetProperty("cost").GetInt32(), "embassy price");
    foreach (var row in probe.RootElement.GetProperty("score").EnumerateArray())
    {
        var s = State(1);
        s.Players[1] = new PlayerState { Id = 1, Score = 10000 };
        s.Grid[0].Owner = 1;
        s.Grid[0].Improvement = new ImprovementState { Type = 1, Level = row.GetProperty("level").GetInt32(), Xp = row.GetProperty("xp").GetInt32() };
        ActionExecutor.Simulate(s, new DecreasePopulationAction { PlayerId = 1, Target = new(0,0) });
        Equal(10000 - s.Players[1].Score, row.GetProperty("loss").GetInt32(), "population score loss");
    }
}
using (var probe = JsonDocument.Parse(File.ReadAllText(Probe("bridge_probe.json"))))
    foreach (var row in probe.RootElement.EnumerateArray().Where(r => r.TryGetProperty("north", out _) && r.GetProperty("direction").GetInt32() != 8))
    {
        var s = State(3);
        s.Tile(new(1,0)).Terrain = row.GetProperty("north").GetBoolean() ? 3 : 1;
        s.Tile(new(2,1)).Terrain = row.GetProperty("east").GetBoolean() ? 3 : 1;
        s.Tile(new(1,2)).Terrain = row.GetProperty("south").GetBoolean() ? 3 : 1;
        s.Tile(new(0,1)).Terrain = row.GetProperty("west").GetBoolean() ? 3 : 1;
        Equal(BuildGeometry.BridgeLevel(s, new(1,1)), row.GetProperty("direction").GetInt32() == 5 ? 1 : 0, "bridge orientation");
    }

// Original-engine route update: a five-move budget accepts a 5.5-cost
// winding path through a city. Check the whole network, including untouched tiles.
using (var fixture = JsonDocument.Parse(File.ReadAllText("polysharp/tests/fixtures/route_budget.json")))
{
    var s = TraceStateIO.LoadSnapshot(fixture.RootElement.GetProperty("snapshot"), data);
    var expected = fixture.RootElement.GetProperty("water_routes").EnumerateArray()
        .Select(c => new WorldCoordinates(c[0].GetInt32(),c[1].GetInt32())).ToHashSet();
    Routes.Update(s);
    foreach (var t in s.Grid)
        Equal(t.WaterRoute ? 1 : 0, expected.Contains(new(t.X,t.Y)) ? 1 : 0, $"route budget ({t.X},{t.Y})");
}

using (var fixture = JsonDocument.Parse(File.ReadAllText(Probe("resource_modifiers_probe.json"))))
{
    foreach (var tribe in fixture.RootElement.GetProperty("tribes").EnumerateArray())
        foreach (var modifier in tribe.GetProperty("modifiers").EnumerateObject())
            Equal(BitConverter.SingleToInt32Bits(Resources.Modifier(data,tribe.GetProperty("tribe").GetInt32(),int.Parse(modifier.Name))),
                BitConverter.SingleToInt32Bits(modifier.Value.GetSingle()),"continent resource weight");
    var rng = new XxHash32(61003);
    foreach (var hash in fixture.RootElement.GetProperty("hashes").EnumerateArray())
    {
        var x=hash.GetProperty("x").GetInt32(); var y=hash.GetProperty("y").GetInt32();
        Equal(BitConverter.SingleToInt32Bits(rng.Value(x,y)),BitConverter.SingleToInt32Bits(hash.GetProperty("value").GetSingle()),"coordinate hash value");
        var index=0;
        foreach (var value in hash.GetProperty("values").EnumerateArray())
            Equal(BitConverter.SingleToInt32Bits(rng.Value(x,y,index++)),BitConverter.SingleToInt32Bits(value.GetSingle()),"resource hash value");
        index=1;
        foreach (var selection in hash.GetProperty("selection").EnumerateArray())
            Equal(rng.Range(0,index++,x,y,10),selection.GetInt32(),"resource hash selection");
    }
}

foreach (var line in File.ReadLines("polysharp/tests/fixtures/lost_city.jsonl"))
{
    using var fixture = JsonDocument.Parse(line);
    var row=fixture.RootElement;
    var s=State(row.GetProperty("width").GetInt32());
    s.WorldSeed=row.GetProperty("seed").GetInt32();
    var tribe=row.GetProperty("tribe").GetInt32();
    s.Players[1]=new PlayerState { Id=1,TribeId=tribe };
    foreach (var before in row.GetProperty("before").EnumerateArray())
    {
        var tile=TraceStateIO.LoadTile(before);tile.ContinentTribe=tribe;
        s.Grid[tile.Y*s.Width+tile.X]=tile;
    }
    var center=row.GetProperty("center");
    Resources.LostCity(s,new(center[0].GetInt32(),center[1].GetInt32()),1);
    foreach (var after in row.GetProperty("after").EnumerateArray())
    {
        var expected=TraceStateIO.LoadTile(after);var tile=s.Tile(new(expected.X,expected.Y));
        var label=$"lost city seed {s.WorldSeed} tribe {tribe} ({tile.X},{tile.Y})";
        Equal(tile.Terrain,expected.Terrain,label+" terrain");
        Equal(tile.Altitude,expected.Altitude,label+" altitude");
        Equal(tile.Resource ?? -1,expected.Resource ?? -1,label+" resource");
        Equal(tile.Effects.Contains(1) ? 1:0,expected.Effects.Contains(1) ? 1:0,label+" flooded");
        Equal(tile.Improvement?.Type ?? 0,expected.Improvement?.Type ?? 0,label+" improvement");
    }
}

// Unknown action execution must fail visibly, never increase successful parity.
var path = Path.GetTempFileName();
try
{
    var init = File.ReadLines("traces/holdout_v22.jsonl").First(l => l.Contains("\"kind\": \"init\""));
    using var initDoc = JsonDocument.Parse(init);
    var snapshot = initDoc.RootElement.GetProperty("snapshot");
    var bad = new { kind = "action", game = initDoc.RootElement.GetProperty("game").GetInt32(), seq = 1,
        turn = snapshot.GetProperty("turn").GetInt32(), active_player_id = snapshot.GetProperty("active_player_id").GetInt32(),
        action_taken = new { action_type = "FutureUnsupportedAction", PlayerId = 1 }, map_delta = Array.Empty<object>(), players = Array.Empty<object>() };
    File.WriteAllLines(path, ["{\"kind\":\"header\",\"games\":1,\"schema\":2.2}", init, JsonSerializer.Serialize(bad)]);
    var report = new TraceReplay(path, data).Run();
    Equal(report.Actions, 1, "error action counted");
    Equal(report.ExecErrors, 1, "error reported");
    Equal(report.Ok, 0, "error is not success");
}
finally { File.Delete(path); }
Console.WriteLine($"PASS: {checks} comparisons against recorded engine answers and error-handling regression checks.");
return 0;
}
