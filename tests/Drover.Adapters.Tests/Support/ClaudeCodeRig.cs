namespace Drover.Adapters.Tests.Support;

/// <summary>A Claude plan provider wired to a fake runner that answers each conformance scenario as the tool would.</summary>
public sealed record ClaudeCodeRig(FakeClaudeRunner Runner, ClaudeCodeProvider Provider, ProviderUnderTest Subject, SettableOptions<ClaudeRunnerOptions> Options)
{
    #region Public Methods

    public static ClaudeCodeRig Start(string scenario, TimeProvider? time = null)
    {
        var runner = new FakeClaudeRunner(TestKeys.Generate(), Script(scenario));

        // A profile the runner never made: what a sign-in removed in the runner looks like.
        var profile = scenario == ConformanceScenarios.InvalidKey
            ? Convert.ToHexStringLower(RandomNumberGenerator.GetBytes(16))
            : runner.SignedInProfile();
        var options = new SettableOptions<ClaudeRunnerOptions>(runner.Options());
        var provider = new ClaudeCodeProvider(new FixtureHttpClientFactory(runner), options, time ?? TimeProvider.System);
        var connection = new ModelEndpoint(ClaudeCodeSignIn.ConnectionKind, AnthropicProvider.BaseAddress)
        {
            SignInDetails = new Dictionary<string, string>(StringComparer.Ordinal) { [ClaudeCodeSignIn.ProfileDetail] = profile },
        };
        var subject = new ProviderUnderTest(provider, connection, profile, "sonnet", () => runner.Turns) { Wire = ClaudeRunnerWire.Instance };
        return new ClaudeCodeRig(runner, provider, subject, options);
    }

    #endregion

    #region Private Methods

    private static Func<JsonObject, int, IReadOnlyList<string>> Script(string scenario) => scenario switch
    {
        ConformanceScenarios.Streaming => (_, _) => FakeClaudeRunner.Reply("Hello", " there", "."),
        ConformanceScenarios.ToolCall => (_, turn) => turn == 1
            ? FakeClaudeRunner.ToolUse("toolu_weather", $"{ClaudeCodeTurn.ToolPrefix}get_weather", """{"city":""", "\"Paris\"}")
            : FakeClaudeRunner.Reply("It is sunny in Paris."),
        ConformanceScenarios.RateLimited => (_, _) =>
        [
            FakeClaudeRunner.RateLimit("rejected", DateTimeOffset.UtcNow.AddMinutes(30).ToUnixTimeSeconds()),
            FakeClaudeRunner.Failed("rate_limit"),
            FakeClaudeRunner.Result(isError: true),
        ],
        "context_length_exceeded" => (_, _) =>
        [
            FakeClaudeRunner.Failed("invalid_request", "message_over_context_limit", "Prompt is too long"),
            FakeClaudeRunner.Result(isError: true),
        ],
        _ => (_, _) => FakeClaudeRunner.Reply("Hello there."),
    };

    #endregion
}
