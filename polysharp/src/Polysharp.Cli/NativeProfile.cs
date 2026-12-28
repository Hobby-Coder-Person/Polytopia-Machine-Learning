using System.Diagnostics;
using System.Text.Json;
using Polysharp.Native;

/// <summary>Per-stage costs of the ML interface over fixed serialized states.</summary>
static class NativeProfile
{
    public static int Run(string path,int limit)
    {
        using var engine=new NativeEngine();
        var states=File.ReadLines(path).Take(limit).Select(l=>{ using var d=JsonDocument.Parse(l);var e=d.RootElement;
            return Convert.FromBase64String((e.TryGetProperty("before",out var b) ? b:e.GetProperty("state")).GetString()!); }).ToList();
        var stages=new Dictionary<string,TimeSpan>();var counts=new Dictionary<string,long>();
        T Stage<T>(string name,Func<T> action) { var t=Stopwatch.StartNew();var r=action();stages[name]=stages.GetValueOrDefault(name)+t.Elapsed;return r; }
        var removed=new Dictionary<string,int>();
        LegalProfile.Enabled=true;
        foreach(var blob in states)
        {
            using var m=Stage("load",()=>engine.Load(blob));
            if(m.ActivePlayer==255 || m.IsOver) continue;
            LegalProfile.Enabled=false;
            using var raw=Stage("legal_raw",()=>m.LegalActions());
            LegalProfile.Enabled=true;
            using var explored=Stage("legal_explored_only",()=>m.LegalActions(exploredOnly:true));
            LegalProfile.Enabled=false;
            counts["actions_raw"]=counts.GetValueOrDefault("actions_raw")+raw.Count;
            counts["actions_explored_only"]=counts.GetValueOrDefault("actions_explored_only")+explored.Count;
            var kept=Enumerable.Range(0,explored.Count).Select(i=>Convert.ToBase64String(explored.Bytes(i))).ToHashSet();
            for(var i=0;i<raw.Count;i++)
                if(!kept.Contains(Convert.ToBase64String(raw.Bytes(i)))) removed[raw.Names[i]]=removed.GetValueOrDefault(raw.Names[i])+1;
            Stage("isvalid_once_each",()=>{ foreach(var c in raw.Commands) m.IsValid(c);return 0; });
            Stage("command_bytes_each",()=>{ for(var i=0;i<raw.Count;i++) m.CommandBytes(raw.Commands[i]);return 0; });
            Stage("observe_fog",()=>m.Observe(m.ActivePlayer,false,raw.Count));
            Stage("ai_command",()=>{ using var c=m.AiCommand();return 0; });
            Stage("serialize",()=>m.Serialize());
        }
        Console.WriteLine(JsonSerializer.Serialize(new { states=states.Count,
            milliseconds=stages.ToDictionary(s=>s.Key,s=>Math.Round(s.Value.TotalMilliseconds,1)),counts,removed_by_explored_filter=removed,
            move_rejections=LegalProfile.Rejections,
            legal_breakdown_explored_only=LegalProfile.Stages.OrderByDescending(s=>s.Value.Ticks).ToDictionary(s=>s.Key,s=>new {
                ms=Math.Round(s.Value.Ticks*1000.0/Stopwatch.Frequency,1),calls=s.Value.Calls,rejected=s.Value.Rejected,
                us_per_call=Math.Round(s.Value.Ticks*1e6/Stopwatch.Frequency/Math.Max(1,s.Value.Calls),1) }) },
            new JsonSerializerOptions { WriteIndented=true }));
        return 0;
    }
}
