namespace Drover.Server.Tests.Sandboxes;

/// <summary>The proxy's stateless tokens: one sandbox's token opens that sandbox only, and nothing altered or foreign opens any.</summary>
public sealed class EgressTokensTests
{
    #region Private Fields

    private static readonly Guid sandbox = Guid.Parse("0193a8f0-0000-7000-8000-0000000000aa");

    private static readonly Guid other = Guid.Parse("0193a8f0-0000-7000-8000-0000000000bb");

    #endregion

    #region Public Methods

    [Fact]
    public void A_token_verifies_for_its_sandbox_and_survives_a_new_instance_on_the_same_keys()
    {
        var keys = new Microsoft.AspNetCore.DataProtection.EphemeralDataProtectionProvider();
        var token = new EgressTokens(keys).Issue(sandbox);

        new EgressTokens(keys).Verify(sandbox, token).Should().BeTrue();
    }

    [Fact]
    public void A_token_does_not_verify_for_another_sandbox_or_on_other_keys()
    {
        var keys = new Microsoft.AspNetCore.DataProtection.EphemeralDataProtectionProvider();
        var token = new EgressTokens(keys).Issue(sandbox);

        new EgressTokens(keys).Verify(other, token).Should().BeFalse();
        new EgressTokens(new Microsoft.AspNetCore.DataProtection.EphemeralDataProtectionProvider()).Verify(sandbox, token).Should().BeFalse();
    }

    [Theory]
    [InlineData("")]
    [InlineData("not a token")]
    [InlineData("AAAA")]
    public void Text_that_is_not_a_token_does_not_verify_and_does_not_throw(string text) =>
        new EgressTokens(new Microsoft.AspNetCore.DataProtection.EphemeralDataProtectionProvider()).Verify(sandbox, text).Should().BeFalse();

    [Fact]
    public void A_token_with_one_character_changed_or_cut_short_does_not_verify()
    {
        var tokens = new EgressTokens(new Microsoft.AspNetCore.DataProtection.EphemeralDataProtectionProvider());
        var token = tokens.Issue(sandbox);
        var changed = string.Concat(token.AsSpan(0, 10), token[10] == 'A' ? "B" : "A", token.AsSpan(11));

        tokens.Verify(sandbox, changed).Should().BeFalse();
        tokens.Verify(sandbox, token[..^4]).Should().BeFalse();
        tokens.Verify(sandbox, new string('A', 5000)).Should().BeFalse();
    }

    #endregion
}
