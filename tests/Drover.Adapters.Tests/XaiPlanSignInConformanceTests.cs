namespace Drover.Adapters.Tests;

/// <summary>
/// The xAI plan's sign-in by device code through the shared poll suite, against an in-memory authorization server.
/// Every answer the sign-in treats as "the sign-in is over" on a refresh is asked for in turn. A 401 or 403 whose
/// body does not name one of those answers is not in this list.
/// </summary>
public sealed class XaiPlanSignInConformanceTests : ModelSignInPollConformance
{
    #region Properties

    protected override IReadOnlyList<string> EndedAnswers { get; } =
    [
        "invalid_grant",
        "refresh_token_expired",
        "refresh_token_invalidated",
        "refresh_token_reused",
    ];

    #endregion

    #region Protected Methods

    protected override SignInPollRig Rig(SignInServerAnswer answer, string? endedAnswer = null)
    {
        var server = new XaiPlanAuthServer { RefreshAnswer = answer, EndedCode = endedAnswer ?? "invalid_grant" };

        return new SignInPollRig(
            server.SignIn(),
            () => server.Device = DeviceAnswer.Approved,
            () => server.Device = DeviceAnswer.Refused,
            () => server.TokenRequests,
            endedAnswer);
    }

    #endregion
}
