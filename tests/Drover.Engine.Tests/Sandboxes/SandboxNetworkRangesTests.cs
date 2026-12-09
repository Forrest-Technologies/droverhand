namespace Drover.Engine.Tests.Sandboxes;

public sealed class SandboxNetworkRangesTests
{
    #region Public Methods

    public static TheoryData<string> Blocks { get; } = [.. SandboxNetworkRanges.PrivateIPv4, .. SandboxNetworkRanges.PrivateIPv6];

    [Theory]
    [MemberData(nameof(Blocks))]
    public void Every_block_parses_as_a_network(string block)
    {
        IPNetwork.TryParse(block, out _).Should().BeTrue();
    }

    [Theory]
    [MemberData(nameof(Blocks))]
    public void Every_block_is_private_by_the_outbound_rule_at_both_ends(string block)
    {
        var network = IPNetwork.Parse(block);

        PrivateAddresses.Contains(network.BaseAddress).Should().BeTrue($"the first address of {block}");
        PrivateAddresses.Contains(LastAddress(network)).Should().BeTrue($"the last address of {block}");
    }

    [Fact]
    public void The_two_families_hold_blocks_of_their_own_family_only()
    {
        SandboxNetworkRanges.PrivateIPv4.Select(IPNetwork.Parse).Should().OnlyContain(block => block.BaseAddress.AddressFamily == AddressFamily.InterNetwork);
        SandboxNetworkRanges.PrivateIPv6.Select(IPNetwork.Parse).Should().OnlyContain(block => block.BaseAddress.AddressFamily == AddressFamily.InterNetworkV6);
    }

    [Fact]
    public void The_open_network_keeps_the_reserved_blocks_the_provider_list_once_missed()
    {
        SandboxNetworkRanges.PrivateIPv4.Should().Contain(["0.0.0.0/8", "127.0.0.0/8", "192.0.0.0/24", "198.18.0.0/15", "224.0.0.0/3"]);
        SandboxNetworkRanges.PrivateIPv6.Should().HaveCount(7);
    }

    #endregion

    #region Private Methods

    private static IPAddress LastAddress(IPNetwork network)
    {
        var bytes = network.BaseAddress.GetAddressBytes();

        for (var bit = network.PrefixLength; bit < bytes.Length * 8; bit++)
        {
            bytes[bit / 8] |= (byte)(0x80 >> (bit % 8));
        }

        return new IPAddress(bytes);
    }

    #endregion
}
