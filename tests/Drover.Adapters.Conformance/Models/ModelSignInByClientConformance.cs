namespace Drover.Adapters.Conformance.Models;

/// <summary>One request that reached the service running the provider's own client: what it was asked to do, for which profile, and the code it was given.</summary>
public sealed record ClientSignInRequest(string Action, string? Profile, string? Code)
{
    #region Public Methods

    public override string ToString() => $"{nameof(ClientSignInRequest)} {Action}";

    #endregion
}


/// <summary>What a <see cref="ClientSignInRequest"/> asked the service to do.</summary>
public static class ClientSignInActions
{
    #region Private Fields

    public const string Start = "start";

    public const string Code = "code";

    public const string Remove = "remove";

    #endregion
}


/// <summary>
/// A sign-in aimed at a fake of the service that runs the provider's own client. <see cref="AcceptedCode"/> is a code
/// the client takes; <see cref="RefusedCode"/> is one shaped like a code that the client refuses.
/// </summary>
public sealed record ClientSignInRig(
    IModelSignIn SignIn,
    Func<IReadOnlyList<ClientSignInRequest>> Received,
    string AcceptedCode,
    string RefusedCode);


/// <summary>
/// What every <see cref="IModelSignIn"/> must do whose sign-in the provider's own, unmodified client runs, rather than
/// DroverHand (docs/adr/0040). The client makes the address and its own PKCE values and keeps the credentials, so the
/// browser-flow promises of <see cref="ModelSignInConformance"/> are the client's, not DroverHand's. What holds here:
/// the person pastes the code at an https address; the code goes to the client once and is kept nowhere; the token set
/// names only the client's profile; nothing is renewed by DroverHand; a token set kept before the client ran the
/// sign-in ends; signing out removes the profile, and a new sign-in removes the one it replaces, once it succeeds.
/// </summary>
public abstract class ModelSignInByClientConformance
{
    #region Private Fields

    private static readonly Uri loopback = new("http://127.0.0.1:53692/callback");

    #endregion

    #region Adapter Hooks

    protected abstract ClientSignInRig Rig();

    #endregion

    #region Starting

    [Fact]
    public void The_kind_has_a_name_and_takes_a_device_with_or_without_a_listener()
    {
        var rig = Rig();

        rig.SignIn.Kind.Should().NotBeNullOrWhiteSpace();
        rig.SignIn.DisplayName.Should().NotBeNullOrWhiteSpace();
        rig.SignIn.AcceptsRedirect(null).Should().BeTrue("a device with no listener pastes the code");
        rig.SignIn.AcceptsRedirect(loopback).Should().BeTrue("a device that listens is sent to the same page");
        rig.SignIn.AcceptsRedirect(new Uri("https://example.com/callback")).Should().BeFalse("only a loopback address is a listener");
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task Every_device_pastes_the_code_from_an_https_page_the_client_made(bool listens)
    {
        var rig = Rig();

        var step = await rig.SignIn.Begin(Attempt(listens ? loopback : null), CancellationToken.None);

        step.Wait.Should().Be(ModelSignInWait.Paste);
        step.Address.Scheme.Should().Be(Uri.UriSchemeHttps);
        step.Code.Should().BeNull("the code is shown on the provider's page, not by DroverHand");
        step.Kept.Should().NotBeEmpty("the attempt names the profile the client signs in");
        rig.Received().Should().ContainSingle().Which.Action.Should().Be(ClientSignInActions.Start);
    }

    [Fact]
    public async Task Two_attempts_sign_in_two_profiles()
    {
        var rig = Rig();

        var first = await rig.SignIn.Begin(Attempt(), CancellationToken.None);
        var second = await rig.SignIn.Begin(Attempt(), CancellationToken.None);

        second.Kept.Should().NotBeEquivalentTo(first.Kept);
    }

    #endregion

    #region Finishing

    [Fact]
    public async Task A_pasted_code_reaches_the_client_once_and_the_token_set_holds_only_the_profile()
    {
        var rig = Rig();
        var attempt = await Begun(rig);

        var tokens = await rig.SignIn.Finish(attempt, new ModelSignInReturn(rig.AcceptedCode), CancellationToken.None);

        tokens.Should().NotBeNull();
        var codes = rig.Received().Where(request => request.Action == ClientSignInActions.Code).ToList();
        codes.Should().ContainSingle().Which.Code.Should().Be(rig.AcceptedCode);
        codes[0].Profile.Should().NotBeNull();
        tokens!.RefreshToken.Should().BeNull("the client keeps its own credentials");
        tokens.ExpiresAt.Should().BeNull("DroverHand renews nothing");
        new[] { tokens.AccessToken }.Concat(tokens.Details.Values).Should().NotContain(value => value.Contains(rig.AcceptedCode, StringComparison.Ordinal));
        tokens.Details.Values.Should().Contain(codes[0].Profile!);
    }

    [Theory]
    [InlineData("")]
    [InlineData("   ")]
    [InlineData("no-separator")]
    [InlineData("two words#here")]
    public async Task A_paste_that_is_not_a_whole_code_is_refused_and_may_be_pasted_again_without_reaching_the_client(string pasted)
    {
        var rig = Rig();
        var attempt = await Begun(rig);

        var refused = (await FluentActions.Awaiting(() => rig.SignIn.Finish(attempt, new ModelSignInReturn(pasted), CancellationToken.None))
            .Should().ThrowAsync<ModelSignInRefusedException>()).Which;

        refused.Kept.Should().BeEmpty("the person may paste again");
        rig.Received().Should().NotContain(request => request.Action == ClientSignInActions.Code);
    }

    [Fact]
    public async Task A_paste_far_longer_than_any_code_is_refused_without_reaching_the_client()
    {
        var rig = Rig();
        var attempt = await Begun(rig);

        await FluentActions.Awaiting(() => rig.SignIn.Finish(attempt, new ModelSignInReturn($"{new string('a', 8 * 1024)}#b"), CancellationToken.None))
            .Should().ThrowAsync<ModelSignInRefusedException>();

        rig.Received().Should().NotContain(request => request.Action == ClientSignInActions.Code);
    }

    [Fact]
    public async Task A_code_the_client_refuses_is_refused_in_words_that_name_no_code()
    {
        var rig = Rig();
        var attempt = await Begun(rig);

        var refused = (await FluentActions.Awaiting(() => rig.SignIn.Finish(attempt, new ModelSignInReturn(rig.RefusedCode), CancellationToken.None))
            .Should().ThrowAsync<ModelSignInRefusedException>()).Which;

        refused.Message.Should().NotContain(rig.RefusedCode);
        refused.Kept.Should().BeEmpty("a refused code keeps nothing");
    }

    [Fact]
    public async Task Finishing_removes_the_profile_of_the_sign_in_it_replaces()
    {
        var rig = Rig();
        var earlier = await SignedIn(rig);
        var attempt = await Begun(rig, earlier.Details);

        var tokens = await rig.SignIn.Finish(attempt, new ModelSignInReturn(rig.AcceptedCode), CancellationToken.None);

        var removed = rig.Received().Where(request => request.Action == ClientSignInActions.Remove).ToList();
        removed.Should().ContainSingle();
        earlier.Details.Values.Should().Contain(removed[0].Profile!);
        tokens!.Details.Values.Should().NotContain(removed[0].Profile!);
    }

    [Fact]
    public async Task An_attempt_that_is_not_finished_leaves_the_earlier_sign_in_alone()
    {
        var rig = Rig();
        var earlier = await SignedIn(rig);
        var attempt = await Begun(rig, earlier.Details);

        await FluentActions.Awaiting(() => rig.SignIn.Finish(attempt, new ModelSignInReturn(rig.RefusedCode), CancellationToken.None))
            .Should().ThrowAsync<ModelSignInRefusedException>();

        rig.Received().Should().NotContain(request => request.Action == ClientSignInActions.Remove);
    }

    #endregion

    #region Renewing and Signing Out

    [Fact]
    public async Task Renewing_asks_nothing_and_keeps_the_token_set()
    {
        var rig = Rig();
        var tokens = await SignedIn(rig);
        var before = rig.Received().Count;

        var renewed = await rig.SignIn.Refresh(tokens, CancellationToken.None);

        renewed.Should().BeEquivalentTo(tokens);
        rig.Received().Should().HaveCount(before);
    }

    [Fact]
    public async Task A_token_set_kept_before_the_client_ran_the_sign_in_ends_when_renewed()
    {
        var rig = Rig();
        var old = new ModelTokens { AccessToken = "old-access-token", RefreshToken = "old-refresh-token", ExpiresAt = DateTimeOffset.UnixEpoch };

        await FluentActions.Awaiting(() => rig.SignIn.Refresh(old, CancellationToken.None)).Should().ThrowAsync<SignInEndedException>();
        rig.Received().Should().BeEmpty();
    }

    [Fact]
    public async Task Signing_out_removes_the_profile()
    {
        var rig = Rig();
        var tokens = await SignedIn(rig);

        await rig.SignIn.Revoke(tokens, CancellationToken.None);

        var removed = rig.Received().Where(request => request.Action == ClientSignInActions.Remove).ToList();
        removed.Should().ContainSingle();
        tokens.Details.Values.Should().Contain(removed[0].Profile!);
    }

    [Fact]
    public async Task Signing_out_a_token_set_kept_before_the_client_ran_the_sign_in_asks_nothing()
    {
        var rig = Rig();

        await rig.SignIn.Revoke(new ModelTokens { AccessToken = "old-access-token", RefreshToken = "old-refresh-token" }, CancellationToken.None);

        rig.Received().Should().BeEmpty();
    }

    [Fact]
    public async Task A_token_set_and_a_paste_print_nothing_secret()
    {
        var rig = Rig();
        var tokens = await SignedIn(rig);

        tokens.ToString().Should().NotContain(tokens.AccessToken);
        new ModelSignInReturn(rig.AcceptedCode).ToString().Should().NotContain(rig.AcceptedCode);
    }

    #endregion

    #region Private Methods

    private static ModelSignInAttempt Attempt(Uri? listener = null, IReadOnlyDictionary<string, string>? earlier = null) =>
        new(Guid.NewGuid(), Random(), Random(), Random(), listener)
        {
            Earlier = earlier ?? new Dictionary<string, string>(StringComparer.Ordinal),
        };

    private static async Task<ModelSignInAttempt> Begun(ClientSignInRig rig, IReadOnlyDictionary<string, string>? earlier = null)
    {
        var attempt = Attempt(earlier: earlier);
        var step = await rig.SignIn.Begin(attempt, CancellationToken.None);
        return attempt with { Begun = step.Kept };
    }

    private static async Task<ModelTokens> SignedIn(ClientSignInRig rig)
    {
        var attempt = await Begun(rig);
        return (await rig.SignIn.Finish(attempt, new ModelSignInReturn(rig.AcceptedCode), CancellationToken.None))!;
    }

    private static string Random() => Convert.ToHexStringLower(RandomNumberGenerator.GetBytes(16));

    #endregion
}
