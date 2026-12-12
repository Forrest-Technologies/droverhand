namespace Drover.Adapters.Tests;

/// <summary>
/// Runs the Copilot adapter against GitHub with a GitHub user token the owner supplies in
/// DROVER_TEST_COPILOT_GITHUB_TOKEN (a token from a completed registered-app sign-in). These tests are explicit
/// and carry the Live trait: the normal run, and pull request CI, never execute them. The test exchanges that
/// GitHub credential for a Copilot bearer and uses the returned account endpoint. Run it with:
/// <c>DROVER_TEST_COPILOT_GITHUB_TOKEN=... dotnet test --project tests/Drover.Adapters.Tests -- --explicit only --filter-trait "Live=true" --filter-class Drover.Adapters.Tests.CopilotLiveTests</c>.
/// Each run bills the signed-in Copilot plan.
/// </summary>
[Trait("Live", "true")]
public sealed class CopilotLiveTests
{
    #region Constants

    private const string TokenVariable = "DROVER_TEST_COPILOT_GITHUB_TOKEN";

    #endregion

    #region Token exchange (#526)

    /// <summary>
    /// The registered-app GitHub token is exchanged for the account's short-lived Copilot credential. If exchange,
    /// catalog discovery, or chat fails, ADR 0029 and the internal-wire compatibility are reopened.
    /// </summary>
    [Fact(Explicit = true)]
    public async Task Registered_app_token_is_exchanged_and_lists_models_and_answers()
    {
        var live = Build();
        var github = new ModelTokens { AccessToken = ReadToken() };
        var tokens = await live.SignIn.Refresh(github, TestContext.Current.CancellationToken);
        var connection = new ModelEndpoint(ModelConnectionKinds.CopilotSignIn, live.Provider.FixedAddress!)
        {
            SignInDetails = tokens.Details,
        };

        tokens.AccessToken.Should().NotBe(github.AccessToken);
        var models = await live.Provider.ListModels(
            connection,
            tokens.AccessToken,
            TestContext.Current.CancellationToken);
        models.Should().NotBeEmpty("the exchanged Copilot token should list the signed-in plan's models");
        Note($"Exchanged token listed {models.Count} models. First: {models[0].Id}.");

        var client = live.Provider.CreateChatClient(
            connection,
            tokens.AccessToken,
            models[0].Id,
            new ModelSettings { MaxOutputTokens = 32 });
        var response = await client.Ask("Reply with the single word: ready", new ChatOptions { MaxOutputTokens = 32 });
        response.Text.Should().NotBeNullOrWhiteSpace();
        Note($"Copilot chat from {models[0].Id}: {response.Text}");
    }

    #endregion

    #region Test Setup

    private static Live Build()
    {
        var services = new ServiceCollection();
        services.AddLogging();
        services.AddCopilotPlanProvider();
        var provider = services.BuildServiceProvider();
        return new(
            provider.GetRequiredService<CopilotPlanProvider>(),
            provider.GetRequiredService<CopilotPlanSignIn>());
    }

    private static string ReadToken() =>
        Environment.GetEnvironmentVariable(TokenVariable)
        ?? throw new InvalidOperationException(
            $"Set {TokenVariable} to a GitHub user token from a completed Copilot registered-app sign-in to run the live tests.");

    private static void Note(string message) => TestContext.Current.SendDiagnosticMessage(message);

    #endregion

    #region Nested Types

    private sealed record Live(CopilotPlanProvider Provider, CopilotPlanSignIn SignIn);

    #endregion
}
