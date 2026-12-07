namespace Drover.Domain.Tests;

/// <summary>The network rules a sandbox is given, normalized so the same rules are the same value.</summary>
public sealed class NetworkPolicyTests
{
    [Fact]
    public void Normalized_trims_lowercases_deduplicates_and_sorts_hosts()
    {
        var policy = new NetworkPolicy(
            NetworkAccess.Allowlist,
            ["  Beta.Example.com ", "alpha.example.com", "BETA.example.com", "ALPHA.example.com", "   ", ""]);

        var normalized = policy.Normalized();

        normalized.Access.Should().Be(NetworkAccess.Allowlist);
        normalized.AllowedHosts.Should().Equal("alpha.example.com", "beta.example.com");
    }

    [Fact]
    public void Normalized_clears_hosts_when_not_allowlist_and_handles_nulls()
    {
        var off = new NetworkPolicy(NetworkAccess.Off, ["a.example.com"]).Normalized();
        var open = new NetworkPolicy(NetworkAccess.Open, ["b.example.com"]).Normalized();
        var nothing = new NetworkPolicy(NetworkAccess.Allowlist, null!).Normalized();
        var withNulls = new NetworkPolicy(
            NetworkAccess.Allowlist,
            ["ok.example.com", null!, " ", "OK.example.com"]).Normalized();

        off.AllowedHosts.Should().BeEmpty();
        open.AllowedHosts.Should().BeEmpty();
        nothing.AllowedHosts.Should().BeEmpty();
        withNulls.AllowedHosts.Should().Equal("ok.example.com");
    }
}
