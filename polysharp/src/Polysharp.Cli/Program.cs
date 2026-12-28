using System.Text.Json;
using System.Text.Json.Serialization;
using Polysharp.Core.IO;
using Polysharp.Core.Parity;

if (args.Length < 1)
{
    Console.WriteLine("""
        polysharp — headless C# engine for The Battle of Polytopia game logic,
        validated against action-level oracle traces of the shipped engine.

        usage:
          polysharp replay <trace.jsonl> [--gamedata <path>] [--no-resync] [--forward]
                           [--games <n[,n...]>] [--report <out.json>] [--strict]
          polysharp native-serve [--binary]      JSON-lines ML worker (--binary: protocol 2 frames)
          polysharp forward-serve [gamedata]     independent JSON-lines simulator
          polysharp forward-validate <fixtures> <report> [--closed-loop]
          polysharp forward-benchmark [report]  paired Core/native command timings
          polysharp native-validate              all-tribe ML validation
          polysharp native-differential [file]   full-state binding fixtures
          polysharp native-benchmark [games] [ml]
          polysharp native-benchmark env [episodes] [size] [players] [max_turns] [--raw] [--selfplay]
          polysharp native-golden-states [out]   sample larger-map states for golden checks
          polysharp native-golden <out> [files]  ordered legal/observation hashes per state
          polysharp native-profile [states] [n]  per-stage ML interface costs
          polysharp native-legal-diff [--games N --size S --players P --turns T --mode M --random|--alternate --report F]
                                                 fast legal path versus full validation at every decision
        """);
    return 1;
}

var cmd = args[0];
switch (cmd)
{
    case "forward-serve":
        return ForwardServer.Run(args.Length>1?args[1]:"gamedata/GameLogicData28.json");
    case "forward-benchmark":
        return ForwardBenchmarks.Run(args.Length>1?args[1]:"reports/forward_benchmarks.json");
    case "forward-validate":
        return ForwardValidation.Run(args.Length>1 ? args[1]:"polysharp/tests/fixtures/forward_commands.jsonl",args.Length>2 ? args[2]:"reports/forward_parity.json",args.Contains("--closed-loop"),Array.IndexOf(args,"--checkpoint-every") is var checkpointIndex && checkpointIndex>=0?int.Parse(args[checkpointIndex+1]):0);
    case "replay":
        return RunReplay(args);
    case "native-benchmark":
        return NativeBenchmarks.Run(args.Skip(1).ToArray());
    case "native-serve":
        return NativeServer.Run(args.Contains("--binary"));
    case "native-validate":
        return NativeValidation.Run();
    case "native-differential":
        return NativeDifferential.Run(args.Length>1 ? args[1]:"polysharp/tests/fixtures/native_commands.jsonl");
    case "native-golden-states":
        return NativeGolden.States(args.Length>1 ? args[1]:"polysharp/tests/fixtures/native_golden_states.jsonl");
    case "native-golden":
        return NativeGolden.Run(args[1],args.Length>2 ? args[2..]:["polysharp/tests/fixtures/native_commands.jsonl","polysharp/tests/fixtures/native_neutral_commands.jsonl","polysharp/tests/fixtures/native_golden_states.jsonl"]);
    case "native-legal-diff":
        return NativeLegalDiff.Run(args);
    case "native-profile":
        return NativeProfile.Run(args.Length>1 ? args[1]:"polysharp/tests/fixtures/native_golden_states.jsonl",args.Length>2 ? int.Parse(args[2]):100);
    case "routes":
    {
        using var snapshot = JsonDocument.Parse(File.ReadAllText(args[1]));
        var state = TraceStateIO.LoadSnapshot(snapshot.RootElement, GameLogicData.Load("gamedata/GameLogicData28.json"));
        var paths = new List<object>();
        Polysharp.Core.Rules.Routes.Update(state, q => paths.Add(new { pid = q.Player, from = q.From, to = q.To, budget = q.Budget, terrain = q.Terrain, path = q.Path }));
        Console.WriteLine(JsonSerializer.Serialize(new { paths, routes = state.Grid.Where(t => t.WaterRoute).Select(t => new { t.X, t.Y }) },
            new JsonSerializerOptions { IncludeFields = true, PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower }));
        return 0;
    }
    default:
        Console.Error.WriteLine($"unknown command '{cmd}'");
        return 1;
}

static int RunReplay(string[] args)
{
    string? trace = null, gamedata = "gamedata/GameLogicData28.json", reportPath = null, divergencePath = null;
    var resync = true;
    var strict = false;
    var forward = false;
    HashSet<int>? games = null;

    for (var i = 1; i < args.Length; i++)
    {
        switch (args[i])
        {
            case "--gamedata": gamedata = args[++i]; break;
            case "--no-resync": resync = false; break;
            case "--strict": strict = true; break;
            case "--forward": forward = true; break;
            case "--games":
                games = args[++i].Split(',').Select(int.Parse).ToHashSet();
                break;
            case "--report": reportPath = args[++i]; break;
            case "--divergences": divergencePath = args[++i]; break;
            default:
                if (trace == null) trace = args[i];
                else { Console.Error.WriteLine($"unexpected arg {args[i]}"); return 1; }
                break;
        }
    }

    if (trace == null || !File.Exists(trace))
    {
        Console.Error.WriteLine("trace file not found");
        return 1;
    }

    var data = GameLogicData.Load(gamedata);
    Console.WriteLine($"gamedata: {gamedata} ({data.Units.Count} units, {data.Improvements.Count} improvements)");
    Console.WriteLine($"trace:    {trace} {(resync ? "(per-action resync)" : "(closed-loop)")}");

    var replay = new TraceReplay(trace, data);
    using var divergenceLog = divergencePath is null ? null : new StreamWriter(divergencePath);
    replay.DivergenceLog = divergenceLog;
    replay.ForwardCheck = forward;
    var sw = System.Diagnostics.Stopwatch.StartNew();
    TraceReplay.Report report;
    try
    {
        report = replay.Run(resync, games);
    }
    catch (InvalidDataException ex)
    {
        Console.Error.WriteLine(ex.Message);
        return 1;
    }
    sw.Stop();

    Console.WriteLine();
    Console.WriteLine($"actions replayed : {report.Actions,6}   ({sw.ElapsedMilliseconds} ms)");
    Console.WriteLine($"  ok               {report.Ok,6}   {100.0 * report.Ok / Math.Max(1, report.Actions):F2}%");
    Console.WriteLine($"  diverged         {report.Diverged,6}   {100.0 * report.Diverged / Math.Max(1, report.Actions):F2}%");
    Console.WriteLine($"  unchecked-only   {report.UncheckedOnly,6}   {100.0 * report.UncheckedOnly / Math.Max(1, report.Actions):F2}%");
    Console.WriteLine($"  exec_error       {report.ExecErrors,6}   {100.0 * report.ExecErrors / Math.Max(1, report.Actions):F2}%");
    Console.WriteLine();

    Console.WriteLine("  action                       n     ok diverg unchk   err  top diff kinds");
    foreach (var (name, st) in report.ByType.OrderByDescending(kv => kv.Value.Total))
    {
        var top = string.Join(", ", st.DiffKinds
            .Where(kv => !kv.Key.StartsWith("unchecked_"))
            .OrderByDescending(kv => kv.Value)
            .Take(3)
            .Select(kv => $"{kv.Key}×{kv.Value}"));
        Console.WriteLine($"  {name,-26} {st.Total,6} {st.Ok,6} {st.Diverged,6} {st.UncheckedOnly,5} {st.ExecErrors,5}  {top}");
    }

    if (forward)
    {
        Console.WriteLine();
        Console.WriteLine($"forward commands : {report.ForwardCommands,6}   ok {report.ForwardOk}, diverged {report.ForwardDiverged}, errors {report.ForwardErrors}");
        foreach (var (name, st) in report.Forward.OrderByDescending(kv => kv.Value.Total))
        {
            var top = string.Join(", ", st.DiffKinds.OrderByDescending(kv => kv.Value).Take(3).Select(kv => $"{kv.Key}×{kv.Value}"));
            Console.WriteLine($"  {name,-26} {st.Total,6} {st.Ok,6} {st.Diverged,6} {st.ExecErrors,5}  {top}");
        }
    }

    if (!resync)
    {
        Console.WriteLine();
        Console.WriteLine("  first divergence per game (closed loop):");
        foreach (var (g, n) in report.ActionsPerGame.OrderBy(kv => kv.Key))
            Console.WriteLine($"    game {g,2}: {(report.FirstDivergence.TryGetValue(g, out var f) ? f : $"none — all {n} actions exact")}");
    }

    if (reportPath != null)
    {
        var json = JsonSerializer.Serialize(report, new JsonSerializerOptions
        {
            WriteIndented = true,
            IncludeFields = true,
            PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower,
        });
        File.WriteAllText(reportPath, json);
        Console.WriteLine($"\nreport written to {reportPath}");
    }

    return strict && (report.Actions == 0 || report.Ok != report.Actions) ? 2 : 0;
}

namespace Polysharp.Cli
{
    /// <summary>Report serialization shim (TypeStats dictionaries need fields, not properties).</summary>
    internal static class ReportSerialization
    {
    }
}
