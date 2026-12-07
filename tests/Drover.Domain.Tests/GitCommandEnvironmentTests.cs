namespace Drover.Domain.Tests;

/// <summary>
/// The environment that gives git a bot's credentials for one command. The helper is shell text git runs, so these
/// tests ask a real git for credentials through it rather than reading the text.
/// </summary>
public sealed class GitCommandEnvironmentTests
{
    #region Private Fields

    private static readonly GitCredential acme = new("x-access-token", "token-for-acme", DateTimeOffset.UnixEpoch);

    private static readonly GitCredential beta = new("x-access-token", "token-for-beta", DateTimeOffset.UnixEpoch);

    #endregion

    #region Helper

    [Theory]
    [InlineData("https://github.com/acme/website.git", "token-for-acme")]
    [InlineData("https://github.com/ACME/website", "token-for-acme")]
    [InlineData("https://github.com/beta/api.git", "token-for-beta")]
    public async Task Git_is_given_the_credential_of_the_repositorys_owner(string url, string expected)
    {
        var answer = await Fill(url);

        answer.Should().Contain("username=x-access-token").And.Contain($"password={expected}");
    }

    [Theory]
    [InlineData("https://github.com/someone-else/website.git")]
    [InlineData("https://gitlab.example/acme/website.git")]
    public async Task Git_is_given_nothing_for_another_owner_or_host(string url)
    {
        var answer = await Fill(url);

        answer.Should().NotContain("token-for-");
    }

    #endregion

    #region Environment

    [Fact]
    public void No_credential_gives_an_empty_environment()
    {
        GitCommandEnvironment.Build([]).Should().BeEmpty();
    }

    [Fact]
    public void Tokens_are_read_from_variables_and_never_written_into_the_helper()
    {
        var environment = Build();

        environment.Where(pair => pair.Key.StartsWith("GIT_CONFIG_", StringComparison.Ordinal))
            .Should().NotContain(pair => pair.Value.Contains("token-for-", StringComparison.Ordinal));
        environment["GIT_TERMINAL_PROMPT"].Should().Be("0");
    }

    [Theory]
    [InlineData("github.com", "acme; rm -rf /")]
    [InlineData("github.com", "$(id)")]
    [InlineData("evil.com/x) echo", "acme")]
    public void A_name_a_shell_would_read_is_refused(string host, string owner)
    {
        var build = () => GitCommandEnvironment.Build([new GitCommandCredential(host, owner, acme)]);

        build.Should().Throw<ArgumentException>().Which.Message.Should().NotContain(acme.Password);
    }

    #endregion

    #region Private Methods

    private static IReadOnlyDictionary<string, string> Build() => GitCommandEnvironment.Build(
    [
        new GitCommandCredential("github.com", "acme", acme),
        new GitCommandCredential("github.com", "beta", beta),
    ]);

    // The ban keeps product code from starting host processes. This test starts the host's git on purpose: the
    // helper is shell text, and only git running it shows that it hands over the right credential.
#pragma warning disable RS0030
    private static async Task<string> Fill(string url)
    {
        var start = new ProcessStartInfo("git", ["credential", "fill"])
        {
            RedirectStandardInput = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
        };

        // No global or system configuration, so only the environment under test decides.
        start.Environment["GIT_CONFIG_GLOBAL"] = "/dev/null";
        start.Environment["GIT_CONFIG_NOSYSTEM"] = "1";

        foreach (var (key, value) in Build())
        {
            start.Environment[key] = value;
        }

        using var git = Process.Start(start)!;
        await git.StandardInput.WriteAsync($"url={url}\n\n");
        git.StandardInput.Close();
        var output = await git.StandardOutput.ReadToEndAsync(TestContext.Current.CancellationToken);
        await git.WaitForExitAsync(TestContext.Current.CancellationToken);
        return output;
    }
#pragma warning restore RS0030

    #endregion
}
