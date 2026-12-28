namespace Polysharp.Core.Rng;

/// <summary>
/// xxHash32 — an original C# implementation of the public-domain xxHash32
/// algorithm (Yann Collet's spec), structured the way the game's own
/// <c>XXHash</c> hash-function class is organised: a per-instance 32-bit seed
/// plus GetHash overloads over int / byte[] / int[] / uint[].
///
/// The game uses this class as its deterministic gameplay RNG: fixed-size
/// integer inputs are hashed through the seed to produce the next value, so
/// matching the algorithm exactly matches the game's random sequence.
/// </summary>
public sealed class XxHash32
{
    private const uint Prime32_1 = 2654435761u;
    private const uint Prime32_2 = 2246822519u;
    private const uint Prime32_3 = 3266489917u;
    private const uint Prime32_4 = 668265263u;
    private const uint Prime32_5 = 374761393u;

    private readonly uint _seed;

    public XxHash32(int seed) => _seed = (uint)seed;
    public float Value(int x, int y) => (float)GetHash(new int[] { x,y }) * (1f / 4294967296f);
    public float Value(int x, int y, int index) => (float)GetHash(new int[] { x,y,index }) * (1f / 4294967296f);
    public int Range(int min, int max, int x, int y, int index) =>
        min + (int)(GetHash(new int[] { x,y,index }) % (uint)(max-min));

    public uint GetHash(int value) => GetHash(BitConverter.GetBytes(value));

    public uint GetHash(ReadOnlySpan<uint> values)
    {
        Span<byte> bytes = stackalloc byte[sizeof(uint) * values.Length];
        for (var i = 0; i < values.Length; i++)
            BitConverter.GetBytes(values[i]).CopyTo(bytes[(sizeof(uint) * i)..]);
        return GetHash(bytes);
    }

    public uint GetHash(ReadOnlySpan<int> values)
    {
        Span<byte> bytes = stackalloc byte[sizeof(int) * values.Length];
        for (var i = 0; i < values.Length; i++)
            BitConverter.GetBytes(values[i]).CopyTo(bytes[(sizeof(int) * i)..]);
        return GetHash(bytes);
    }

    public uint GetHash(ReadOnlySpan<byte> data)
    {
        var len = data.Length;
        uint h32;

        if (len >= 16)
        {
            var limit = len - 16;
            var v1 = _seed + Prime32_1 + Prime32_2;
            var v2 = _seed + Prime32_2;
            var v3 = _seed;
            var v4 = _seed - Prime32_1;

            var offset = 0;
            do
            {
                v1 = CalcSubHash(v1, ReadUInt32(data, offset));
                offset += 4;
                v2 = CalcSubHash(v2, ReadUInt32(data, offset));
                offset += 4;
                v3 = CalcSubHash(v3, ReadUInt32(data, offset));
                offset += 4;
                v4 = CalcSubHash(v4, ReadUInt32(data, offset));
                offset += 4;
            } while (offset <= limit);

            h32 = RotateLeft(v1, 1) + RotateLeft(v2, 7) + RotateLeft(v3, 12) + RotateLeft(v4, 18);
        }
        else
        {
            h32 = _seed + Prime32_5;
        }

        h32 += (uint)len;

        var remaining = len & ~15;
        while (remaining + 4 <= len)
        {
            h32 += ReadUInt32(data, remaining) * Prime32_3;
            h32 = RotateLeft(h32, 17) * Prime32_4;
            remaining += 4;
        }

        while (remaining < len)
        {
            h32 += data[remaining] * Prime32_5;
            h32 = RotateLeft(h32, 11) * Prime32_1;
            remaining++;
        }

        return Finalize(h32);
    }

    private static uint Finalize(uint value)
    {
        value ^= value >> 15;
        value *= Prime32_2;
        value ^= value >> 13;
        value *= Prime32_3;
        value ^= value >> 16;
        return value;
    }

    private static uint CalcSubHash(uint value, uint readValue)
    {
        value += readValue * Prime32_3;
        value = RotateLeft(value, 17) * Prime32_4;
        return value;
    }

    private static uint ReadUInt32(ReadOnlySpan<byte> data, int offset) =>
        (uint)(data[offset] | (data[offset + 1] << 8) | (data[offset + 2] << 16) | (data[offset + 3] << 24));

    private static uint RotateLeft(uint value, int count) => (value << count) | (value >> (32 - count));
}
