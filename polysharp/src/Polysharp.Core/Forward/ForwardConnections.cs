using Polysharp.Core.Actions;
using Polysharp.Core.Model;

namespace Polysharp.Core.Forward;

public sealed partial class ForwardSimulator
{
    IEnumerable<GameAction> Connections(GameState s,int player)
    {
        var capital=s.Players[player].StartPos;
        var reached=new HashSet<WorldCoordinates>();var queue=new Queue<WorldCoordinates>();
        if(s.InBounds(capital) && s.Tile(capital).Owner==player && s.Tile(capital).Improvement?.Type==1)
        {reached.Add(capital);queue.Enqueue(capital);}
        while(queue.TryDequeue(out var at))
            foreach(var tile in Area(s,at,1))
            {
                var next=new WorldCoordinates(tile.X,tile.Y);
                var from=s.Tile(at);
                if(reached.Contains(next) || tile.Owner!=from.Owner && tile.Owner!=0 && s.Players.ContainsKey(from.Owner) && !s.AreAllies(from.Owner,tile.Owner)) continue;
                bool RoadNode(TileData t)=>t.Road || t.Improvement?.Type==1 || t.Improvement is {} imp && s.Data!.RouteOpeners.ContainsKey(imp.Type);
                if(!(RoadNode(from) && RoadNode(tile) || from.WaterRoute && tile.WaterRoute)) continue;
                reached.Add(next);queue.Enqueue(next);
            }
        // ActionUtils.PerformConnectedCityChanges pushes in city-tile order (MapDataExtensions.GetPlayerCityTiles, row
        // by row); the stack runs them backwards, which matters when a connection levels a city up and its trigger
        // halts the stack with the rest still pending (forward fuzzing, fwd_r2 g000007 seq 3404).
        // The capital is among the city tiles but never among the connected cities (MapDataExtensions.FindConnectedCities
        // starts from it): a recaptured capital still connected for its former owner is disconnected (fwd_r2 g000007).
        foreach(var tile in s.Grid.Where(t=>t.Owner==player && t.Improvement?.Type==1).Reverse())
        {
            var at=new WorldCoordinates(tile.X,tile.Y);var city=tile.Improvement!;
            var connected=reached.Contains(at) && at!=capital;
            if(connected && city.ConnectedToCapitalOfPlayer==0)
                yield return new ConnectCityAction {PlayerId=player,Coordinates=at};
            else if(connected && city.ConnectedToCapitalOfPlayer!=player)
                yield return new ChangeCityConnectionAction {PlayerId=player,Coordinates=at};
            else if(!connected && city.ConnectedToCapitalOfPlayer!=0)
                yield return new DisconnectCityAction {PlayerId=player,Coordinates=at};
        }
    }
}
