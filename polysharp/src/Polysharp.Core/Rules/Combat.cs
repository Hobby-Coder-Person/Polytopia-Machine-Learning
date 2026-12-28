using Polysharp.Core.Model;

namespace Polysharp.Core.Rules;

/// <summary>Deterministic damage on the installed version 123 ruleset.</summary>
public static class Combat
{
    public static int RetaliationDamage(GameState s,UnitState attacker,UnitState defender)
    {
        var data=s.Data!;var attack=data.UnitCombat[attacker.Type].Attack+(attacker.HasEffect(2)?5:0);
        var defence=data.UnitCombat[defender.Type].Defence;
        long aForce=(long)attack*10*attacker.Hp*100/MaxHealth(s,attacker);
        long dForce=(long)defence*DefenceBonus(s,defender)*defender.Hp*100/MaxHealth(s,defender);
        var total=aForce+dForce;if(total==0)return 0;
        long numerator=dForce*defence*45,denominator=total*100;
        return (int)((numerator*10/denominator+5)/10)*10;
    }
    public static int MaxHealth(GameState s, UnitState u)
    {
        var body = u.Passenger ?? u;
        return (s.Data?.UnitMaxHp(body.Type) ?? 100) + (body.PromotionLevel > 0 ? 50 : 0);
    }

    public static int DefenceBonus(GameState s, UnitState u)
    {
        var data = s.Data ?? throw new InvalidOperationException("combat needs gamedata");
        var tile = s.Tile(new(u.X, u.Y));
        var bonus = 10;
        if (s.GetPlayer(u.Owner) is { } owner)
            foreach (var tech in owner.UnlockedTechnologies)
                if (data.TechDefenceBonuses.TryGetValue(tech, out var bonuses)
                    && bonuses.TryGetValue(tile.Terrain, out var b)) bonus = Math.Max(bonus, b);
        if (tile.Improvement?.Type == ImprovementState.TypeCity && tile.Owner == u.Owner
            && data.UnitHasAbility(u.Type, "fortify"))
            bonus = tile.Improvement.Rewards.Contains(1) ? 40 : Math.Max(bonus, 15);
        if (u.HasEffect(1)) bonus /= 2;
        return bonus;
    }

    public static int AttackDamage(GameState s, UnitState attacker, UnitState defender)
    {
        var data = s.Data ?? throw new InvalidOperationException("combat needs gamedata");
        var attack = data.UnitCombat[attacker.Type].Attack;
        if (attacker.HasEffect(2)) attack += 5; // legacy Boosted; current Swarm grants Swift (6).
        var defence = data.UnitCombat[defender.Type].Defence;
        var aMax = MaxHealth(s, attacker);
        var dMax = MaxHealth(s, defender);
        // Integer ratios keep half-up ties exact (no floating point drift).
        long aForce = (long)attack * 10 * attacker.Hp * 100 / aMax;
        long dForce = (long)defence * DefenceBonus(s, defender) * defender.Hp * 100 / dMax;
        long total = aForce + dForce;
        if (attack == 0 || total == 0) return 0;
        long numerator = aForce * attack * 45;
        long denominator = total * 100;
        return checked((int)((numerator * 10 / denominator + 5) / 10) * 10);
    }
}
