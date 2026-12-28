using System.Text.Json;
using Polysharp.Native;

static class NativeDifferential
{
    public static int Run(string path)
    {
        using var engine=new NativeEngine();var cases=0;var legalCases=0;var types=new HashSet<string>();
        foreach(var line in File.ReadLines(path))
        {
            using var fixture=JsonDocument.Parse(line);var f=fixture.RootElement;
            using var match=engine.Load(Convert.FromBase64String(f.GetProperty("before").GetString()!));
            var input=Convert.FromBase64String(f.GetProperty("command").GetString()!);
            using var command=match.DecodeCommand(input);
            if(!match.CommandBytes(command).AsSpan().SequenceEqual(input)) throw new Exception($"Wire round-trip mismatch at case {cases}");
            if(!match.IsValid(command).Ok) throw new Exception($"Fixture command is invalid at case {cases}");
            if(match.ActivePlayer!=255)
            {
                using var legal=match.LegalActions();
                var actual=legal.Commands.Select(c=>Convert.ToBase64String(match.CommandBytes(c))).ToHashSet();
                var expected=f.GetProperty("legal").EnumerateArray().Select(v=>v.GetString()!).ToHashSet();
                if(!actual.SetEquals(expected)) throw new Exception($"Legal mask mismatch case {cases} {f.GetProperty("kind")} missing={string.Join(',',expected.Except(actual))} extra={string.Join(',',actual.Except(expected))}");
                legalCases++;
            }
            var result=match.Execute(command);if(!result.Ok) throw new Exception(result.Error);
            var after=match.Serialize();var reference=Convert.FromBase64String(f.GetProperty("after").GetString()!);
            if(!after.AsSpan().SequenceEqual(reference))
            {
                var first=Enumerable.Range(0,Math.Min(after.Length,reference.Length)).FirstOrDefault(i=>after[i]!=reference[i],-1);
                throw new Exception($"Full serialized state mismatch case {cases} {f.GetProperty("kind")} at byte {first}; sizes {after.Length}/{reference.Length}");
            }
            cases++;types.Add(f.GetProperty("kind").GetString()!);
        }
        Console.WriteLine(JsonSerializer.Serialize(new { passed=true,cases,legal_cases=legalCases,command_types=types.Order(),
            fixture=path,scope="Exact original command encoding, Python/native legal sets and whole serialized state after execution. Scenario coverage is defined by the fixture file." },new JsonSerializerOptions { WriteIndented=true }));
        return cases>0 ? 0:1;
    }
}
