namespace Drover.Adapters.Tests;

/// <summary>
/// Poe's sign-in through the shared suite. The exchange answers a key and no refresh token, so the rotation and
/// ended-answer cases do not apply (<see cref="RefreshesTokens"/>); the rest of the suite does. The exchange is a
/// form, so the rig reads the fields rather than a JSON body.
/// </summary>
public sealed class PoeSignInConformanceTests : ModelSignInConformance
{
    #region Properties

    protected override IReadOnlyList<string> EndedAnswers { get; } = [];

    protected override bool RefreshesTokens => false;

    #endregion

    #region Protected Methods

    protected override SignInRig Rig(SignInServerAnswer answer, string? endedAnswer = null)
    {
        var rig = new PoeSignInRig();

        return new SignInRig(
            rig.SignIn,
            rig.Options.CurrentValue.RedirectUri,
            state => new ModelSignInReturn(rig.Provider.Approve(state)),
            state => new ModelSignInReturn($"error=access_denied&state={Uri.EscapeDataString(state)}"),
            () => [.. rig.Provider.Exchanges.Select(form => new SignInTokenRequest(
                form["grant_type"],
                form.GetValueOrDefault("code"),
                form.GetValueOrDefault("code_verifier"),
                null))],
            endedAnswer);
    }

    #endregion
}
