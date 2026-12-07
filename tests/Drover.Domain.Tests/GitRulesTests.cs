namespace Drover.Domain.Tests;

/// <summary>What a pasted personal access token and the id of its account may be.</summary>
public sealed class GitRulesTests
{
    #region Public Methods

    [Theory]
    [InlineData("ghp_abcdefghijklmnopqrstuvwxyz0123456789")]
    [InlineData("github_pat_11ABCDEFG0_abcdefghijklmnopqrstuvwxyz")]
    public void A_token_without_spaces_or_control_characters_is_accepted(string token) =>
        GitRules.TokenProblem(token).Should().BeNull();

    [Theory]
    [InlineData(null)]
    [InlineData("")]
    public void A_missing_token_asks_for_one(string? token) =>
        GitRules.TokenProblem(token).Should().Be("Paste a personal access token.");

    [Theory]
    [InlineData("two words")]
    [InlineData("line\nbreak")]
    [InlineData("tab\there")]
    [InlineData("bell\a")]
    public void A_token_with_spaces_or_control_characters_is_refused(string token) =>
        GitRules.TokenProblem(token).Should().Contain("no spaces or line breaks");

    [Fact]
    public void A_token_longer_than_any_host_issues_is_refused()
    {
        GitRules.TokenProblem(new string('a', GitRules.MaxTokenCharacters)).Should().BeNull();
        GitRules.TokenProblem(new string('a', GitRules.MaxTokenCharacters + 1)).Should().Contain("too long");
    }

    [Fact]
    public void A_token_accounts_id_fits_its_column_and_cannot_be_an_installation_id()
    {
        var id = GitRules.TokenAccountId(new string('a', GitRules.MaxLoginCharacters));

        id.Should().StartWith(GitRules.TokenAccountPrefix);
        id.Length.Should().BeLessThanOrEqualTo(64, "external_id is a 64 character column");
        long.TryParse(id, out _).Should().BeFalse("an installation id is a number");
    }

    #endregion
}
