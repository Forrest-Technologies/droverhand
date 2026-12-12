namespace Drover.Adapters.Tests;

/// <summary>
/// Copilot's bundled public-client device-code poll through the shared poll suite.
/// </summary>
public sealed class CopilotPlanPollSignInConformanceTests : ModelSignInPollConformance
{
    #region Properties

    protected override IReadOnlyList<string> EndedAnswers { get; } = ["invalid_grant", "bad_refresh_token", "401", "403"];

    #endregion

    #region Protected Methods

    protected override SignInPollRig Rig(SignInServerAnswer answer, string? endedAnswer = null)
    {
        // Exercise actual GitHub rotation on each conformance refresh.
        var github = new CopilotAuthServer
        {
            GitHubLifetimeSeconds = 30,
            RefreshAnswer = answer,
            EndedAnswer = endedAnswer,
        };
        return new SignInPollRig(
            github.SignIn(),
            github.Approve,
            github.Refuse,
            () => github.TokenRequests,
            endedAnswer);
    }

    #endregion
}
