namespace Drover.Adapters.Docker;

/// <summary>
/// Hands out /29 blocks from the operator's range, one per sandbox network. A /29 holds the gateway, the server and the
/// sandbox with room to spare, and a /16 holds 8,192 of them. The start of the search comes from the sandbox's key, so
/// two servers asked at once rarely pick the same block, and the search takes the next free one.
/// </summary>
internal static class SubnetPool
{
    #region Constants

    private const int BlockSize = 8;

    #endregion

    #region Public Methods

    /// <summary>Reads <c>a.b.c.d/n</c>, an IPv4 block between /8 and /24 that starts on its own boundary.</summary>
    public static bool TryParse(string text, out (uint Start, int Blocks) range)
    {
        range = default;

        var slash = text.IndexOf('/', StringComparison.Ordinal);

        if (slash < 0
            || !IPAddress.TryParse(text[..slash], out var address)
            || address.AddressFamily != AddressFamily.InterNetwork
            || !int.TryParse(text[(slash + 1)..], NumberStyles.None, CultureInfo.InvariantCulture, out var prefix)
            || prefix is < 8 or > 24)
        {
            return false;
        }

        var start = ToNumber(address);
        var size = 1u << (32 - prefix);

        if (start % size != 0)
        {
            return false;
        }

        range = (start, (int)(size / BlockSize));

        return true;
    }

    /// <summary>The first block of the range, from a start taken from <paramref name="key"/>, that no used block overlaps. Null when none is free.</summary>
    public static string? Next(string range, Guid key, IReadOnlyCollection<string> used)
    {
        _ = TryParse(range, out var pool);
        var taken = used.Select(Number).Where(number => number is not null).Select(number => number!.Value / BlockSize).ToHashSet();
        var first = (int)(BitConverter.ToUInt32(key.ToByteArray(), 12) % (uint)pool.Blocks);

        for (var step = 0; step < pool.Blocks; step++)
        {
            var block = (first + step) % pool.Blocks;

            if (!taken.Contains(pool.Start / BlockSize + (uint)block))
            {
                return $"{FromNumber(pool.Start + (uint)block * BlockSize)}/29";
            }
        }

        return null;
    }

    #endregion

    #region Private Methods

    private static uint? Number(string subnet) =>
        subnet.EndsWith("/29", StringComparison.Ordinal) && IPAddress.TryParse(subnet[..^3], out var address)
            && address.AddressFamily == AddressFamily.InterNetwork
                ? ToNumber(address)
                : null;

    private static uint ToNumber(IPAddress address) => BinaryPrimitives.ReadUInt32BigEndian(address.GetAddressBytes());

    private static IPAddress FromNumber(uint number)
    {
        var bytes = new byte[4];
        BinaryPrimitives.WriteUInt32BigEndian(bytes, number);

        return new IPAddress(bytes);
    }

    #endregion
}
