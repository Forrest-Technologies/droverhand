namespace Drover.Domain.Tests;

/// <summary>
/// The order a space's bot defaults compare sandboxes and networks in, and limits read back from storage: the
/// comparisons a locked default rests on never follow an enumeration's declared order by accident, and a limit no save
/// accepts is read as no limit.
/// </summary>
public sealed class BotDefaultsTests
{
    #region Order

    [Fact]
    public void Sandbox_policies_and_networks_keep_their_stored_values_and_reach_in_order_of_looseness()
    {
        Enum.GetValues<SandboxPolicy>().Select(policy => (int)policy).Should().Equal(0, 1, 2, 3);
        Enum.GetValues<SandboxPolicy>().Should().Equal(SandboxPolicy.None, SandboxPolicy.Private, SandboxPolicy.Subtree, SandboxPolicy.Named);
        Enum.GetValues<NetworkAccess>().Should().Equal(NetworkAccess.Off, NetworkAccess.Allowlist, NetworkAccess.Open);

        Enum.GetValues<SandboxPolicy>().Select(BotDefaults.Reach).Should().Equal(0, 1, 2, 3);
        Enum.GetValues<NetworkAccess>().Select(BotDefaults.Reach).Should().Equal(0, 1, 2);
    }

    [Fact]
    public void The_stricter_of_two_choices_and_the_lower_of_two_limits_are_picked_whichever_comes_first()
    {
        BotDefaults.Stricter(SandboxPolicy.Subtree, SandboxPolicy.Private).Should().Be(SandboxPolicy.Private);
        BotDefaults.Stricter(SandboxPolicy.None, SandboxPolicy.Named).Should().Be(SandboxPolicy.None);
        BotDefaults.Stricter(NetworkAccess.Open, NetworkAccess.Allowlist).Should().Be(NetworkAccess.Allowlist);
        BotDefaults.Stricter(NetworkAccess.Off, NetworkAccess.Open).Should().Be(NetworkAccess.Off);
        BotDefaults.Lower(8, 3).Should().Be(3);
        BotDefaults.Lower(null, 3).Should().Be(3);
        BotDefaults.Lower(8, null).Should().Be(8);
        BotDefaults.Lower(null, null).Should().BeNull();
    }

    [Fact]
    public void A_locked_sandbox_ceiling_lowers_each_part_and_leaves_a_stricter_one_alone()
    {
        var locked = new BotDefaults { SandboxPolicy = SandboxPolicy.Private, SandboxNetwork = NetworkAccess.Allowlist, SandboxChangeable = false };

        locked.SandboxCeiling(SandboxPolicy.Subtree, NetworkAccess.Open, true).Should().Be((SandboxPolicy.Private, NetworkAccess.Allowlist, false));
        locked.SandboxCeiling(SandboxPolicy.Private, NetworkAccess.Off, false).Should().Be((SandboxPolicy.Private, NetworkAccess.Off, false));
        (locked with { SandboxPolicy = SandboxPolicy.None }).SandboxCeiling(SandboxPolicy.Subtree, NetworkAccess.Open, true)
            .Should().Be((SandboxPolicy.None, NetworkAccess.Off, false));
        (locked with { SandboxChangeable = true }).SandboxCeiling(SandboxPolicy.Subtree, NetworkAccess.Open, true)
            .Should().Be((SandboxPolicy.Subtree, NetworkAccess.Open, true), "a default bots may loosen is no ceiling");
    }

    #endregion

    #region Limits

    [Fact]
    public void A_limit_stored_below_what_a_save_accepts_is_read_as_no_limit()
    {
        var made = new BotDefaults { MaxSteps = -3, MaxTokens = 0, MaxDelegations = -1 };
        var read = JsonSerializer.Deserialize<BotDefaults>("""{"maxSteps":0,"maxTokens":-5,"maxDelegations":0}""", JsonSerializerOptions.Web)!;

        made.Should().Match<BotDefaults>(defaults => defaults.MaxSteps == null && defaults.MaxTokens == null && defaults.MaxDelegations == null);
        read.Should().Match<BotDefaults>(defaults => defaults.MaxSteps == null && defaults.MaxTokens == null && defaults.MaxDelegations == 0,
            "a run may be kept from handing work over at all");
    }

    #endregion
}
