namespace Drover.Adapters.Tests;

/// <summary>
/// What the xAI plan sign-in puts on the wire: the device-code start, which verification page is opened, how long a
/// code lasts, what a refresh keeps, and that a setting changes the next request. The desktop listener's address is
/// accepted and never sent.
/// </summary>
public sealed class XaiPlanSignInWireTests
{
    #region Private Fields

    private static CancellationToken Token => TestContext.Current.CancellationToken;

    #endregion

    #region Starting

    [Fact]
    public async Task The_start_posts_the_client_the_scope_and_the_referrer_and_ignores_the_redirect()
    {
        var server = new XaiPlanAuthServer();
        var signIn = server.SignIn();

        var step = await signIn.Begin(Attempt(new Uri("http://127.0.0.1:9/anywhere")), Token);

        var sent = server.Sent.Should().ContainSingle().Subject;
        sent.Method.Should().Be(HttpMethod.Post);
        sent.Address.Should().Be(new Uri("https://auth.x.ai/oauth2/device/code"));
        sent.Fields["client_id"].Should().Be(new XaiPlanOptions().ClientId);
        sent.Fields["scope"].Should().Be(new XaiPlanOptions().Scopes);
        sent.Fields["referrer"].Should().Be("drover");
        sent.Fields.Keys.Should().NotContain("redirect_uri");
        step.Wait.Should().Be(ModelSignInWait.Poll);
        step.Code.Should().NotBeNullOrWhiteSpace();
        step.Address.Scheme.Should().Be(Uri.UriSchemeHttps);
        signIn.CanReturnToServer.Should().BeFalse();
    }

    [Fact]
    public async Task A_verification_page_is_used_only_when_it_is_https()
    {
        var complete = new XaiPlanAuthServer
        {
            VerificationUriComplete = "https://auth.x.ai/device?user_code=made-up",
            VerificationUri = "https://auth.x.ai/device",
        };
        (await complete.SignIn().Begin(Attempt(null), Token)).Address.AbsoluteUri.Should().StartWith("https://auth.x.ai/device?user_code=");

        var page = new XaiPlanAuthServer
        {
            VerificationUriComplete = "http://auth.x.ai/device?user_code=made-up",
            VerificationUri = "https://auth.x.ai/device",
        };
        (await page.SignIn().Begin(Attempt(null), Token)).Address.Should().Be(new Uri("https://auth.x.ai/device"));

        var neither = new XaiPlanAuthServer
        {
            VerificationUriComplete = "http://auth.x.ai/device",
            VerificationUri = "not-a-url",
        };
        var beginning = () => neither.SignIn().Begin(Attempt(null), Token);
        (await beginning.Should().ThrowAsync<ModelProviderException>()).Which.Message
            .Should().Be("The provider returned a verification address that is not a web address.");
    }

    [Fact]
    public async Task The_code_lasts_at_most_fifteen_minutes()
    {
        var server = new XaiPlanAuthServer { StartExpiresIn = 10000 };

        var step = await server.SignIn().Begin(Attempt(null), Token);

        step.Lifetime.Should().Be(TimeSpan.FromMinutes(15));
    }

    [Fact]
    public async Task A_missing_interval_is_left_unset()
    {
        var server = new XaiPlanAuthServer { StartInterval = null };

        (await server.SignIn().Begin(Attempt(null), Token)).Interval.Should().BeNull();
    }

    [Fact]
    public async Task An_empty_client_id_is_refused_and_names_the_setting()
    {
        var server = new XaiPlanAuthServer();
        server.Options.CurrentValue = new XaiPlanOptions { ClientId = "" };

        var beginning = () => server.SignIn().Begin(Attempt(null), Token);

        (await beginning.Should().ThrowAsync<ModelProviderException>()).Which.Message.Should().Contain(XaiPlanOptions.Section);
    }

    [Fact]
    public async Task A_relative_address_is_refused_and_names_the_setting()
    {
        var server = new XaiPlanAuthServer();
        server.Options.CurrentValue = new XaiPlanOptions { StartAddress = new Uri("/device/code", UriKind.Relative) };

        var beginning = () => server.SignIn().Begin(Attempt(null), Token);

        (await beginning.Should().ThrowAsync<ModelProviderException>()).Which.Message
            .Should().Contain(XaiPlanOptions.Section).And.Contain(nameof(XaiPlanOptions.StartAddress));
    }

    #endregion

    #region Polling

    [Fact]
    public async Task A_slow_down_names_the_interval()
    {
        var server = new XaiPlanAuthServer { Device = DeviceAnswer.SlowDown, SlowDownInterval = 9 };
        var signIn = server.SignIn();
        var attempt = await Begun(signIn);

        var finishing = () => signIn.Finish(attempt, new ModelSignInReturn(string.Empty), Token);

        (await finishing.Should().ThrowAsync<ModelSignInSlowDownException>()).Which.Interval.Should().Be(TimeSpan.FromSeconds(9));
    }

    [Theory]
    [InlineData("expired_token")]
    [InlineData("authorization_denied")]
    public async Task A_denied_or_expired_code_refuses_the_attempt(string code)
    {
        var server = new XaiPlanAuthServer { Device = DeviceAnswer.Refused, RefusedCode = code };
        var signIn = server.SignIn();
        var attempt = await Begun(signIn);

        var finishing = () => signIn.Finish(attempt, new ModelSignInReturn(string.Empty), Token);

        await finishing.Should().ThrowAsync<ModelSignInRefusedException>();
        server.TokenRequests.Should().BeEmpty();
    }

    #endregion

    #region Refreshing

    [Fact]
    public async Task A_refresh_with_no_refresh_token_ends_the_sign_in_and_asks_nothing()
    {
        var server = new XaiPlanAuthServer();
        var signIn = server.SignIn();
        var tokens = new ModelTokens
        {
            AccessToken = $"xai-{Guid.NewGuid():N}",
            ExpiresAt = TimeProvider.System.GetUtcNow() - TimeSpan.FromMinutes(1),
        };

        var refreshing = () => signIn.Refresh(tokens, Token);

        await refreshing.Should().ThrowAsync<SignInEndedException>();
        server.Sent.Should().BeEmpty();
    }

    [Fact]
    public async Task A_refresh_without_a_new_refresh_token_keeps_the_old_one()
    {
        var server = new XaiPlanAuthServer();
        var signIn = server.SignIn();
        var first = await SignedIn(server, signIn);
        server.OmitRefreshToken = true;

        var second = await signIn.Refresh(first, Token);
        var third = await signIn.Refresh(second, Token);

        second.RefreshToken.Should().Be(first.RefreshToken);
        third.RefreshToken.Should().Be(first.RefreshToken);
        server.TokenRequests.Select(request => request.RefreshToken).Where(token => token is not null)
            .Should().Equal(first.RefreshToken, first.RefreshToken);
    }

    [Fact]
    public async Task A_refresh_without_an_expiry_lasts_one_hour()
    {
        var clock = new FakeTimeProvider(new DateTimeOffset(2026, 12, 1, 12, 0, 0, TimeSpan.Zero));
        var server = new XaiPlanAuthServer { OmitExpiresIn = true };
        var signIn = server.SignIn(clock);

        var first = await SignedIn(server, signIn);
        var second = await signIn.Refresh(first, Token);

        first.ExpiresAt.Should().Be(clock.GetUtcNow() + TimeSpan.FromHours(1));
        second.ExpiresAt.Should().Be(clock.GetUtcNow() + TimeSpan.FromHours(1));
    }

    [Fact]
    public async Task A_refresh_the_provider_rejects_without_an_ended_code_does_not_end_the_sign_in()
    {
        var server = new XaiPlanAuthServer();
        var signIn = server.SignIn();
        var tokens = await SignedIn(server, signIn);
        server.RefreshStatus = HttpStatusCode.Unauthorized;
        server.RefreshError = "unauthorized";

        var refreshing = () => signIn.Refresh(tokens, Token);

        var failure = (await refreshing.Should().ThrowAsync<ModelProviderException>()).Which;
        failure.Should().NotBeOfType<SignInEndedException>();
        failure.ToString().Should().NotContain(tokens.RefreshToken);
    }

    #endregion

    #region Settings

    [Fact]
    public async Task A_changed_setting_is_what_the_next_request_sends()
    {
        var server = new XaiPlanAuthServer();
        var signIn = server.SignIn();
        server.Options.CurrentValue = new XaiPlanOptions
        {
            ClientId = "changed-client",
            Scopes = "openid email",
            Referrer = "",
            StartAddress = new Uri("https://auth.example.test/oauth2/device/code"),
            TokenAddress = new Uri("https://auth.example.test/oauth2/token"),
        };
        var attempt = Attempt(new Uri("http://127.0.0.1:9/anywhere"));

        var step = await signIn.Begin(attempt, Token);
        server.Device = DeviceAnswer.Approved;
        await signIn.Finish(attempt with { Begun = step.Kept }, new ModelSignInReturn(string.Empty), Token);

        var start = server.Sent[0];
        start.Address.Should().Be(new Uri("https://auth.example.test/oauth2/device/code"));
        start.Fields["client_id"].Should().Be("changed-client");
        start.Fields["scope"].Should().Be("openid email");
        start.Fields.Should().NotContainKey("referrer");
        start.Fields.Should().NotContainKey("redirect_uri");
        step.Wait.Should().Be(ModelSignInWait.Poll);
        var token = server.Sent[^1];
        token.Address.Should().Be(new Uri("https://auth.example.test/oauth2/token"));
        token.Fields["client_id"].Should().Be("changed-client");
    }

    [Fact]
    public void A_loopback_address_is_accepted_and_another_host_is_not()
    {
        var signIn = new XaiPlanAuthServer().SignIn();

        signIn.AcceptsRedirect(null).Should().BeTrue();
        signIn.AcceptsRedirect(new Uri("http://127.0.0.1:9/anywhere")).Should().BeTrue();
        signIn.AcceptsRedirect(new Uri("http://localhost:1/x")).Should().BeTrue();
        signIn.AcceptsRedirect(new Uri("https://127.0.0.1/x")).Should().BeFalse();
        signIn.AcceptsRedirect(new Uri("http://evil.example.test/x")).Should().BeFalse();
        signIn.AcceptsRedirect(new Uri("http://127.0.0.1:9/anywhere?x=1")).Should().BeFalse();
    }

    #endregion

    #region Private Methods

    private static async Task<ModelSignInAttempt> Begun(XaiPlanSignIn signIn)
    {
        var attempt = Attempt(null);
        var step = await signIn.Begin(attempt, Token);
        return attempt with { Begun = step.Kept };
    }

    private static async Task<ModelTokens> SignedIn(XaiPlanAuthServer server, XaiPlanSignIn signIn)
    {
        var attempt = await Begun(signIn);
        server.Device = DeviceAnswer.Approved;
        return (await signIn.Finish(attempt, new ModelSignInReturn(string.Empty), Token))!;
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
