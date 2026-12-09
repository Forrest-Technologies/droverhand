namespace Drover.Domain.Sandboxes;

/// <summary>
/// The address blocks every sandbox network rule is made from, written once so an adapter and an egress proxy cannot
/// disagree. "Private" is the set the outbound-address rule refuses: loopback, private, shared (carrier-grade NAT),
/// link-local (the cloud metadata address is in it), unspecified, multicast, and the reserved blocks.
/// </summary>
public static class SandboxNetworkRanges
{
    #region Properties

    /// <summary>Every IPv4 address. Denying it is what a closed network means at a provider that takes CIDR blocks.</summary>
    public const string AllIPv4 = "0.0.0.0/0";

    /// <summary>Every IPv6 address.</summary>
    public const string AllIPv6 = "::/0";

    /// <summary>The IPv4 blocks an open network still refuses.</summary>
    public static IReadOnlyList<string> PrivateIPv4 { get; } =
    [
        "0.0.0.0/8",
        "10.0.0.0/8",
        "100.64.0.0/10",
        "127.0.0.0/8",
        "169.254.0.0/16",
        "172.16.0.0/12",
        "192.0.0.0/24",
        "192.168.0.0/16",
        "198.18.0.0/15",
        "224.0.0.0/3",
    ];

    /// <summary>The IPv6 blocks an open network still refuses.</summary>
    public static IReadOnlyList<string> PrivateIPv6 { get; } =
    [
        "::/128",
        "::1/128",
        "::ffff:0:0/96",
        "64:ff9b:1::/48",
        "fc00::/7",
        "fe80::/10",
        "ff00::/8",
    ];

    #endregion
}
