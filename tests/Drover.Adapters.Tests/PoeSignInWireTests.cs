namespace Drover.Adapters.Tests;

/// <summary>
/// What the Poe sign-in puts on the wire, from the provider's page
/// (https://creator.poe.com/docs/external-applications/sign-in-with-poe, read 2026-12-01): the address names the
/// operator's registered app, a loopback callback is spelled localhost, the exchange is a form that keeps the key,
/// an end is honored, and a setting changes the next request.
/// </summary>
public sealed class PoeSignInWireTests
{
    #region Private Fields

    private static readonly Uri desktopReturn = new("http://127.0.0.1:50321/auth/callback");

    private static CancellationToken Token => TestContext.Current.CancellationToken;

    #endregion

    #region Sign-In Address

    [Fact]
    public async Task The_address_names_the_registered_app_and_sends_a_localhost_callback()
    {
        var rig = new PoeSignInRig();
        var attempt = Attempt(desktopReturn);

        var step = await rig.SignIn.Begin(attempt, Token);

        step.Address.GetLeftPart(UriPartial.Path).Should().Be("https://poe.com/oauth/authorize");
        step.Wait.Should().Be(ModelSignInWait.Return);
        var query = FakePoe.Read(step.Address.Query);
        query["client_id"].Should().Be(PoeSignInRig.TestClientId);
        query["redirect_uri"].Should().Be("http://localhost:50321/auth/callback", "a loopback callback is spelled localhost, which reaches a listener on 127.0.0.1");
        query["response_type"].Should().Be("code");
        query["scope"].Should().Be("apikey:create");
        query["code_challenge_method"].Should().Be("S256");
        query["state"].Should().Be(attempt.State);
        query["code_challenge"].Should().NotBeNullOrWhiteSpace();
    }

    [Fact]
    public async Task An_empty_client_id_is_refused_and_names_the_setting()
    {
        var rig = new PoeSignInRig(new PoeSignInOptions());

        var beginning = () => rig.SignIn.Begin(Attempt(desktopReturn), Token);

        (await beginning.Should().ThrowAsync<ModelProviderException>()).Which.Message.Should().Contain(PoeSignInOptions.Section);
    }

    [Fact]
    public async Task A_relative_address_is_refused_and_names_the_setting()
    {
        var rig = new PoeSignInRig(new PoeSignInOptions
        {
            ClientId = PoeSignInRig.TestClientId,
            AuthorizeAddress = new Uri("/authorize", UriKind.Relative),
        });

        var beginning = () => rig.SignIn.Begin(Attempt(desktopReturn), Token);

        (await beginning.Should().ThrowAsync<ModelProviderException>()).Which.Message
            .Should().Contain(PoeSignInOptions.Section).And.Contain(nameof(PoeSignInOptions.AuthorizeAddress));
    }

    [Fact]
    public async Task A_head_with_no_return_address_cannot_start_a_sign_in_here()
    {
        var rig = new PoeSignInRig();

        var beginning = () => rig.SignIn.Begin(Attempt(null), Token);

        await beginning.Should().ThrowAsync<InvalidOperationException>();
    }

    #endregion

    #region Key Exchange

    [Fact]
    public async Task The_exchange_posts_a_form_and_keeps_the_key()
    {
        var rig = new PoeSignInRig();
        var attempt = Attempt(desktopReturn);
        await rig.SignIn.Begin(attempt, Token);

        var tokens = await rig.SignIn.Finish(attempt, new ModelSignInReturn(rig.Provider.Approve(attempt.State)), Token);

        var sent = rig.Provider.Requests.Should().ContainSingle().Subject;
        sent.Method.Should().Be(HttpMethod.Post);
        sent.Uri.Should().Be(new Uri("https://api.poe.com/token"));
        var form = rig.Provider.Exchanges.Should().ContainSingle().Subject;
        form["grant_type"].Should().Be("authorization_code");
        form["client_id"].Should().Be(PoeSignInRig.TestClientId);
        form["code"].Should().StartWith("code-");
        form["redirect_uri"].Should().Be("http://localhost:50321/auth/callback");
        form["code_verifier"].Should().Be(attempt.Verifier);
        tokens!.AccessToken.Should().StartWith("poe-");
        tokens.RefreshToken.Should().BeNull();
        tokens.ExpiresAt.Should().BeNull();
        (await rig.SignIn.Refresh(tokens, Token)).Should().BeSameAs(tokens);
        rig.Provider.Exchanges.Should().ContainSingle("a refresh of a key with no end asks the provider nothing");
    }

    [Fact]
    public async Task A_key_with_no_end_is_returned_as_it_is()
    {
        var rig = new PoeSignInRig();
        var tokens = await SignedIn(rig);

        tokens.ExpiresAt.Should().BeNull();
        (await rig.SignIn.Refresh(tokens, Token)).Should().BeSameAs(tokens);
    }

    [Fact]
    public async Task A_key_with_an_end_ends_once_that_time_passes()
    {
        var clock = new FakeTimeProvider(new DateTimeOffset(2026, 12, 1, 12, 0, 0, TimeSpan.Zero));
        var rig = new PoeSignInRig(clock: clock);
        rig.Provider.ExpiresIn = 60;
        var tokens = await SignedIn(rig);

        tokens.ExpiresAt.Should().Be(clock.GetUtcNow() + TimeSpan.FromSeconds(60));
        (await rig.SignIn.Refresh(tokens, Token)).Should().BeSameAs(tokens);
        clock.Advance(TimeSpan.FromSeconds(60));

        var refreshing = () => rig.SignIn.Refresh(tokens, Token);

        await refreshing.Should().ThrowAsync<SignInEndedException>();
        rig.Provider.Exchanges.Should().ContainSingle("an ended key is not exchanged again");
    }

    [Fact]
    public async Task A_repeated_state_or_code_or_a_broken_encoding_is_refused_and_nothing_is_exchanged()
    {
        var rig = new PoeSignInRig();
        var attempt = Attempt(desktopReturn);
        await rig.SignIn.Begin(attempt, Token);
        var approved = rig.Provider.Approve(attempt.State);
        string[] queries =
        [
            $"{approved}&state=other",
            $"{approved}&code=other",
            "code=abc&state=%ZZ",
        ];

        foreach (var query in queries)
        {
            var finishing = () => rig.SignIn.Finish(attempt, new ModelSignInReturn(query), Token);

            await finishing.Should().ThrowAsync<ModelSignInRefusedException>();
        }

        rig.Provider.Requests.Should().BeEmpty();
    }

    [Fact]
    public async Task A_code_the_provider_will_not_exchange_ends_the_attempt()
    {
        var rig = new PoeSignInRig();
        rig.Provider.ExchangeStatus = HttpStatusCode.BadRequest;
        var attempt = Attempt(desktopReturn);
        await rig.SignIn.Begin(attempt, Token);

        var finishing = () => rig.SignIn.Finish(attempt, new ModelSignInReturn(rig.Provider.Approve(attempt.State)), Token);

        await finishing.Should().ThrowAsync<ModelSignInRefusedException>();
    }

    [Fact]
    public async Task A_provider_that_is_down_is_not_a_refusal()
    {
        var rig = new PoeSignInRig();
        rig.Provider.ExchangeStatus = HttpStatusCode.BadGateway;
        var attempt = Attempt(desktopReturn);
        await rig.SignIn.Begin(attempt, Token);

        var finishing = () => rig.SignIn.Finish(attempt, new ModelSignInReturn(rig.Provider.Approve(attempt.State)), Token);

        (await finishing.Should().ThrowAsync<Exception>()).Which.Should().BeOfType<ModelProviderException>();
    }

    #endregion

    #region Return Addresses

    [Fact]
    public void The_return_address_may_be_loopback_on_any_port_and_nothing_else()
    {
        var rig = new PoeSignInRig();

        rig.SignIn.AcceptsRedirect(desktopReturn).Should().BeTrue();
        rig.SignIn.AcceptsRedirect(new Uri("http://localhost:1/auth/callback")).Should().BeTrue();
        rig.SignIn.AcceptsRedirect(new Uri("https://localhost:1455/auth/callback")).Should().BeFalse();
        rig.SignIn.AcceptsRedirect(new Uri("http://localhost:1455/auth/callback?x=1")).Should().BeFalse();
        rig.SignIn.AcceptsRedirect(new Uri("http://evil.example.test:1455/auth/callback")).Should().BeFalse();
        rig.SignIn.AcceptsRedirect(new Uri("http://localhost:1455/other")).Should().BeFalse();
        rig.SignIn.CanReturnToServer.Should().BeFalse("web and phone sign-in is not offered");
    }

    #endregion

    #region Settings

    [Fact]
    public async Task A_changed_setting_is_what_the_next_request_sends()
    {
        var rig = new PoeSignInRig();
        var before = await rig.SignIn.Begin(Attempt(desktopReturn), Token);
        rig.Options.CurrentValue = new PoeSignInOptions
        {
            ClientId = "other-client",
            AuthorizeAddress = new Uri("https://auth.example.test/authorize"),
            TokenAddress = new Uri("https://auth.example.test/token"),
            Scope = "apikey:create",
        };

        var attempt = Attempt(desktopReturn);
        var after = await rig.SignIn.Begin(attempt, Token);
        await rig.SignIn.Finish(attempt, new ModelSignInReturn(rig.Provider.Approve(attempt.State)), Token);

        before.Address.Host.Should().Be("poe.com");
        after.Address.GetLeftPart(UriPartial.Path).Should().Be("https://auth.example.test/authorize");
        FakePoe.Read(after.Address.Query)["client_id"].Should().Be("other-client");
        rig.Provider.Requests.Single().Uri.Should().Be(new Uri("https://auth.example.test/token"));
        rig.Provider.Exchanges.Single()["client_id"].Should().Be("other-client");
    }

    #endregion

    #region Private Methods

    private static async Task<ModelTokens> SignedIn(PoeSignInRig rig)
    {
        var attempt = Attempt(desktopReturn);
        await rig.SignIn.Begin(attempt, Token);
        return (await rig.SignIn.Finish(attempt, new ModelSignInReturn(rig.Provider.Approve(attempt.State)), Token))!;
    }

    private static ModelSignInAttempt Attempt(Uri? redirect) =>
        new(
            Guid.NewGuid(),
            Convert.ToHexString(RandomNumberGenerator.GetBytes(16)),
            Convert.ToHexString(RandomNumberGenerator.GetBytes(32)),
            Convert.ToHexString(RandomNumberGenerator.GetBytes(16)),
            redirect);

    #endregion
}
