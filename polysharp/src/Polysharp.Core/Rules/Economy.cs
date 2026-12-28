using Polysharp.Core.Model;

namespace Polysharp.Core.Rules;

/// <summary>Version 123 prices, computed from state rather than recorded outcomes.</summary>
public static class Economy
{
    public static int ResearchCost(GameState s, int playerId, int techId)
    {
        var data = s.Data ?? throw new InvalidOperationException("research needs gamedata");
        var player = s.GetPlayer(playerId) ?? throw new ArgumentException("unknown player");
        if (!data.TechTiers.TryGetValue(techId, out var tier)) throw new ArgumentException("unknown tech");
        if (tier==0) return 0;
        var cost = 4 + tier * player.Cities;
        // Exact two-thirds, rounded up: 6 costs 4, not ceil(6 * 0.67) = 5.
        return player.UnlockedTechnologies.Any(data.LiteracyTechs.Contains) ? checked((cost * 2 + 2) / 3) : cost;
    }

    // Public GetEmbassyCostForPlayer probes: independent of city count and Literacy.
    public static int EmbassyCost(int existingEmbassies) => 4 + existingEmbassies * 2;
}
