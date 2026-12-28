using Polysharp.Core.Model;

namespace Polysharp.Core.Rules;

public static class Diplomacy
{
    public static void RecordAttack(GameState state, int attacker, int defender)
    {
        if (attacker == defender || attacker == 0 || defender == 0
            || !state.Players.ContainsKey(attacker) || !state.Players.ContainsKey(defender)) return;
        var previous = state.Relation(attacker, defender);
        state.Players[attacker].Relations[defender] = previous with
        { LastAttackTurn = state.Turn, PreviousAttackTurn = previous.LastAttackTurn };
        state.Players[defender].Relations[attacker] = state.Relation(defender, attacker) with { PreviousAttackTurn = state.Turn };
        state.AttacksToSettle.Add((attacker, defender));
    }

    public static void SetPeace(GameState state, int player, int opponent, bool peace)
    {
        foreach (var (a, b) in new[] { (player, opponent), (opponent, player) })
            state.Players[a].Relations[b] = peace
                ? state.Relation(a,b) with { State = 1 }
                : state.Relation(a,b) with { State = 3, LastPeaceBrokenTurn = state.Turn };
    }
}
