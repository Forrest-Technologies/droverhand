namespace Drover.Adapters.Tests;

/// <summary>
/// The Claude plan through the shared suite, against a fake of the Claude runner. The tool takes no JSON answer, no
/// reasoning setting and no PDF, so it claims none; it reads pictures. The key is the profile's random id.
/// </summary>
public sealed class ClaudeCodeConformanceTests : ModelProviderConformance
{
    #region Public Methods

    protected override ConformanceClaims Claims => new(
        StructuredOutput: false,
        ReasoningText: false,
        ProtectedReasoning: false,
        CachedUsage: false,
        JsonObject: false,
        PdfInput: false);

    protected override ProviderUnderTest Start(string scenario) => ClaudeCodeRig.Start(scenario).Subject;

    #endregion
}


/// <summary>The Claude plan's sign-in through the suite for sign-ins the provider's own client runs.</summary>
public sealed class ClaudeCodeSignInConformanceTests : ModelSignInByClientConformance
{
    #region Public Methods

    protected override ClientSignInRig Rig()
    {
        var runner = new FakeClaudeRunner(TestKeys.Generate());
        var signIn = new ClaudeCodeSignIn(new FixtureHttpClientFactory(runner), new SettableOptions<ClaudeRunnerOptions>(runner.Options()), NullLogger<ClaudeCodeSignIn>.Instance);
        return new ClientSignInRig(signIn, () => runner.Received, FakeClaudeRunner.AcceptedCode, FakeClaudeRunner.RefusedCode);
    }

    #endregion
}
