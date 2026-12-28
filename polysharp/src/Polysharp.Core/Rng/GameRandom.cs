namespace Polysharp.Core.Rng;

/// <summary>
/// The engine's second RNG source: a plain seeded <see cref="System.Random"/>.
///
/// The shipped engine (Unity IL2CPP) runs the classic Knuth subtractive
/// generator for seeded <c>new Random(seed)</c>, and .NET's seeded mode keeps
/// that same algorithm for compatibility — so a seeded <see cref="Random"/>
/// here reproduces the original's sequence. This covers
/// <c>GameStateUtils.utilityRng</c> (AI names/colours) and the unseeded map
/// generator's internal <c>random</c> field (bypassed in reproducible mode by
/// <c>MapGenerator.GenerateWithSeed</c>).
///
/// The gameplay RNG proper is the xxHash32 stream in <see cref="XxHash32"/>.
/// </summary>
public sealed class GameRandom
{
    private readonly Random _random;

    public GameRandom(int seed) => _random = new Random(seed);

    public int Next() => _random.Next();

    public int Next(int maxValue) => _random.Next(maxValue);

    public int Next(int minValue, int maxValue) => _random.Next(minValue, maxValue);

    public double NextDouble() => _random.NextDouble();
}
