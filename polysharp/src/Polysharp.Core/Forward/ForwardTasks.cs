using Polysharp.Core.Actions;
using Polysharp.Core.Model;

namespace Polysharp.Core.Forward;

public sealed partial class ForwardSimulator
{
    static readonly Dictionary<int,string> TaskNames=new()
    {
        [1]="PacifistTask",[2]="GeniusTask",[3]="NetworkTask",[4]="WealthTask",
        [5]="KillerTask",[6]="MetropolisTask",[8]="ExploreLightHouseTask",[9]="ConvertTask"
    };
    IEnumerable<GameAction> TaskChildren(GameState before,GameState s,GameAction action)
    {
        TaskAction Enable(int player,int type)=>new("EnableTaskAction") {PlayerId=player,Type=type};
        if(action is TaskAction taskAction)
        {
            var tasks=s.Players[taskAction.PlayerId].Tasks;var name=TaskNames[taskAction.Type];
            var task=tasks.FirstOrDefault(t=>t.NativeType==name);
            if(task==null) {task=new(name,true,false);tasks.Add(task);}
            task.IsStarted=true;
            if(taskAction.TypeName=="TaskCompletedAction") task.IsCompleted=true;
        }
        if(action is ResearchAction research && s.Data!.RawTechs[research.Type].TryGetProperty("taskUnlocks",out var unlocks))
            foreach(var name in unlocks.EnumerateArray())
                foreach(var pair in TaskNames.Where(p=>p.Value.Equals(name.GetString()+"Task",StringComparison.OrdinalIgnoreCase))) yield return Enable(action.PlayerId,pair.Key);
        if(action is ConnectCityAction && !s.Players[action.PlayerId].Tasks.Any(t=>t.NativeType==TaskNames[3])) yield return Enable(action.PlayerId,3);
        if(action is ConvertAction && s.Players[action.PlayerId].Tasks.FirstOrDefault(t=>t.NativeType==TaskNames[9]) is {IsCompleted:false} conversion) conversion.Counter++;
        foreach(var player in s.Players.Values.Where(p=>p.Id!=255))
        {
            if(player.Kills>before.Players[player.Id].Kills)
            {
                var killer=player.Tasks.FirstOrDefault(t=>t.NativeType==TaskNames[5]);
                if(killer==null) {killer=new(TaskNames[5],false,false);player.Tasks.Add(killer);yield return Enable(player.Id,5);}
                if(!killer.IsCompleted) killer.Counter+=player.Kills-before.Players[player.Id].Kills;
            }
            if(action is EndTurnAction && action.PlayerId==player.Id && player.Tasks.FirstOrDefault(t=>t.NativeType==TaskNames[1]) is {} pacifist && !pacifist.IsCompleted) pacifist.Counter++;
            foreach(var task in player.Tasks.Where(t=>t.IsStarted && !t.IsCompleted))
            {
                bool done=task.NativeType switch
                {
                    "KillerTask"=>task.Counter>=10,
                    "ConvertTask"=>task.Counter>=3,
                    "MetropolisTask"=>s.Grid.Any(t=>t.Owner==player.Id && t.Improvement is {Type:1,Level:>=5}),
                    "NetworkTask"=>s.Grid.Count(t=>t.Owner==player.Id && t.Improvement is {Type:1} city && city.ConnectedToCapitalOfPlayer==player.Id && new WorldCoordinates(t.X,t.Y)!=player.StartPos)>=5,
                    "WealthTask"=>player.Stars>=100,
                    "PacifistTask"=>action is CoordinatesAction {TypeName:"StartTurnAction"} && action.PlayerId==player.Id && task.Counter>=5,
                    "ExploreLightHouseTask"=>s.Grid.Count(t=>t.Improvement?.Type==47 && t.ExploredBy.Contains(player.Id))>=4,
                    "GeniusTask"=>s.Data!.TechTree(player.TribeId).All(player.UnlockedTechnologies.Contains),
                    _=>false
                };
                if(done)
                {
                    task.IsCompleted=true;
                    yield return new TaskAction("TaskCompletedAction") {PlayerId=player.Id,Type=TaskNames.First(p=>p.Value==task.NativeType).Key};
                }
            }
        }
    }
}

public sealed class TaskAction(string typeName):GameAction
{
    public override string TypeName=>typeName;
    public int Type;
    protected override void LoadFields(System.Text.Json.JsonElement a)=>Type=Int(a,"Type_Native");
}
