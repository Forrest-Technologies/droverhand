namespace Drover.Adapters.Tests;

/// <summary>
/// Copilot-specific public-client OAuth behaviour the shared poll suite does not cover: the bundled client identity,
/// malformed verification, token exchange, and local-only sign-out.
/// </summary>
public sealed class CopilotPlanSignInTests
{
    #region Private Fields

    private static CancellationToken Token => TestContext.Current.CancellationToken;

    #endregion

    #region Settings

    [Fact]
    public void A_copilot_plan_is_a_personal_plan() =>
        new CopilotAuthServer().SignIn().IsPersonalPlan.Should().BeTrue();

    [Fact]
    public async Task The_bundled_public_client_id_is_sent_without_a_secret()
    {
        CopilotPlanOptions.ClientId.Should().Be("Iv1.b507a08c87ecfe98");
        var github = new CopilotAuthServer();
        var signIn = github.SignIn();

        var step = await signIn.Begin(LoopbackAttempt(), Token);

        step.Wait.Should().Be(ModelSignInWait.Poll);
        step.Code.Should().Be(CopilotAuthServer.UserCode);
        github.Requests[0].Body.Should().Contain($"client_id={CopilotPlanOptions.ClientId}");
        github.Requests[0].Body.Should().NotContain("client_secret");
        github.Requests[0].Body.Should().NotContain("redirect_uri");
    }

    #endregion

    #region Device Flow

    [Fact]
    public async Task Slow_down_asks_Drover_to_wait_longer()
    {
        var github = new CopilotAuthServer { TokenError = "slow_down", TokenInterval = 12 };
        var signIn = github.SignIn();
        var attempt = await Begun(signIn);

        var finishing = () => signIn.Finish(attempt, new ModelSignInReturn(string.Empty), Token);

        var failure = await finishing.Should().ThrowAsync<ModelSignInSlowDownException>();
        failure.Which.Interval.Should().Be(TimeSpan.FromSeconds(12));
    }

    [Fact]
    public async Task An_expired_device_code_refuses_the_attempt()
    {
        var github = new CopilotAuthServer { TokenError = "expired_token" };
        var signIn = github.SignIn();
        var attempt = await Begun(signIn);

        var finishing = () => signIn.Finish(attempt, new ModelSignInReturn(string.Empty), Token);

        await finishing.Should().ThrowAsync<ModelSignInRefusedException>();
    }

    [Fact]
    public async Task A_verification_address_that_is_not_http_is_refused()
    {
        var github = new CopilotAuthServer { VerificationUri = "javascript:alert(1)" };
        var signIn = github.SignIn();

        var beginning = () => signIn.Begin(DeviceAttempt(), Token);

        await beginning.Should().ThrowAsync<ModelProviderException>();
    }

    #endregion

    #region Tokens

    [Fact]
    public async Task The_github_user_token_is_exchanged_for_a_short_lived_copilot_token_and_account_endpoint()
    {
        var github = new CopilotAuthServer();
        var signIn = github.SignIn();
        var attempt = await Begun(signIn);
        github.Approve();

        var tokens = await signIn.Finish(attempt, new ModelSignInReturn(string.Empty), Token);

        tokens.Should().NotBeNull();
        tokens!.AccessToken.Should().Be("copilot-1");
        tokens.RenewalAccessToken.Should().StartWith("gho_");
        tokens.ExpiresAt.Should().Be(DateTimeOffset.FromUnixTimeSeconds(4102444800));
        tokens.Details[CopilotPlanSignIn.ApiAddressDetail]
            .Should().Be("https://api.individual.githubcopilot.com/");
        tokens.AccountLabel.Should().Be("sam");
        var token = github.Requests.Single(request =>
            request.Uri.AbsolutePath == "/login/oauth/access_token");
        token.Body.Should().Contain($"client_id={CopilotPlanOptions.ClientId}");
        token.Body.Should().NotContain("client_secret");
        var exchange = github.Requests.Single(request =>
            request.Uri.AbsolutePath.Contains("copilot_internal", StringComparison.Ordinal));
        exchange.Headers["Authorization"].Should().StartWith("Bearer gho_");
        exchange.Headers["Editor-Version"].Should().NotBeNullOrWhiteSpace();
        exchange.Headers["Copilot-Integration-Id"].Should().NotBeNullOrWhiteSpace();
        exchange.Headers["User-Agent"].Should().Be(CopilotPlanOptions.UserAgent);
    }

    [Fact]
    public async Task Refresh_exchanges_the_github_renewal_token_without_reauthorizing_github()
    {
        var github = new CopilotAuthServer();
        var signIn = github.SignIn();
        var current = new ModelTokens
        {
            AccessToken = "copilot-old",
            ExpiresAt = DateTimeOffset.Parse("2099-01-01T00:00:00Z"),
            RenewalAccessToken = "gho_only",
        };

        var refreshed = await signIn.Refresh(current, Token);

        refreshed.AccessToken.Should().Be("copilot-1");
        refreshed.RenewalAccessToken.Should().Be("gho_only");
        refreshed.RefreshToken.Should().BeNull();
        github.Requests.Should().ContainSingle(request =>
            request.Uri.AbsolutePath == "/copilot_internal/v2/token");
        github.TokenRequests.Should().BeEmpty();
    }

    [Fact]
    public async Task A_top_level_proxy_endpoint_is_derived_as_the_account_api_address()
    {
        var github = new CopilotAuthServer { TopLevelProxyEndpoint = true };
        var signIn = github.SignIn();
        var attempt = await Begun(signIn);
        github.Approve();

        var tokens = await signIn.Finish(attempt, new ModelSignInReturn(string.Empty), Token);

        tokens!.Details[CopilotPlanSignIn.ApiAddressDetail]
            .Should().Be("https://api.business.githubcopilot.com/");
    }

    [Fact]
    public async Task An_account_label_timeout_does_not_consume_the_completed_token_set()
    {
        var github = new CopilotAuthServer { UserTimeout = true };
        var signIn = github.SignIn();
        var attempt = await Begun(signIn);
        github.Approve();

        var tokens = await signIn.Finish(attempt, new ModelSignInReturn(string.Empty), Token);

        tokens.Should().NotBeNull();
        tokens!.AccessToken.Should().Be("copilot-1");
        tokens.RenewalAccessToken.Should().StartWith("gho_");
        tokens.AccountLabel.Should().BeNull();
        github.Requests.Should().Contain(request =>
            request.Uri.AbsolutePath == "/copilot_internal/v2/token");
    }

    [Fact]
    public async Task Renewing_the_bearer_preserves_a_valid_github_grant_and_its_refresh_token()
    {
        var github = new CopilotAuthServer();
        var current = new ModelTokens
        {
            AccessToken = "copilot-old",
            RenewalAccessToken = "github-current",
            RenewalExpiresAt = DateTimeOffset.UtcNow.AddHours(2),
            RefreshToken = "unused-refresh",
        };

        var renewed = await github.SignIn().Refresh(current, Token);

        renewed.AccessToken.Should().NotBe(current.AccessToken);
        renewed.RenewalAccessToken.Should().Be(current.RenewalAccessToken);
        renewed.RenewalExpiresAt.Should().Be(current.RenewalExpiresAt);
        renewed.RefreshToken.Should().Be(current.RefreshToken);
        github.Requests.Should().ContainSingle().Which.Uri.AbsolutePath.Should().Be("/copilot_internal/v2/token");
    }

    [Theory]
    [InlineData(403, "Retry-After", "90", true, 90)]
    [InlineData(403, "X-RateLimit-Remaining", "0", false, 60)]
    [InlineData(403, "X-RateLimit-Reset", "120", false, 120)]
    [InlineData(429, "Retry-After", "15", false, 15)]
    public async Task Throttling_does_not_end_the_sign_in(
        int status, string header, string value, bool rotate, int delay)
    {
        var handler = new ScriptedHandler((_, _, _) =>
        {
            var response = new HttpResponseMessage((HttpStatusCode)status);
            response.Headers.Add(header, value);
            if (header == "X-RateLimit-Reset")
            {
                response.Headers.Add("X-RateLimit-Remaining", "0");
            }

            return Task.FromResult(response);
        });
        var signIn = new CopilotPlanSignIn(
            new FixtureHttpClientFactory(handler),
            new SettableOptions<CopilotPlanOptions>(new()),
            new FakeTimeProvider(DateTimeOffset.UnixEpoch));
        var current = new ModelTokens
        {
            AccessToken = "copilot-old",
            RenewalAccessToken = "github-current",
            RefreshToken = rotate ? "rotate" : null,
        };

        var refresh = () => signIn.Refresh(current, Token);

        var failure = (await refresh.Should().ThrowAsync<ModelProviderException>()).Which;
        failure.Failure.Should().Be(ModelFailure.RetryLater);
        failure.HttpStatus.Should().Be(status);
        failure.RetryAfter.Should().Be(TimeSpan.FromSeconds(delay));
        handler.Count.Should().Be(1);
    }

    [Fact]
    public async Task Refresh_renews_an_expiring_github_token_before_exchanging_it()
    {
        var github = new CopilotAuthServer();
        var signIn = github.SignIn();
        var current = new ModelTokens
        {
            AccessToken = "copilot-old",
            RenewalAccessToken = "gho_old",
            RenewalExpiresAt = DateTimeOffset.UtcNow,
            RefreshToken = "ghr_old",
        };

        var refreshed = await signIn.Refresh(current, Token);

        refreshed.RenewalAccessToken.Should().Be("gho_access-1");
        refreshed.RefreshToken.Should().Be("ghr_refresh-1");
        refreshed.AccessToken.Should().Be("copilot-1");
        github.TokenRequests.Should().ContainSingle(request => request.Grant == "refresh_token");
        var refresh = github.Requests.Single(request =>
            request.Body.Contains("grant_type=refresh_token", StringComparison.Ordinal));
        refresh.Body.Should().Contain($"client_id={CopilotPlanOptions.ClientId}");
        refresh.Body.Should().NotContain("client_secret");
    }

    [Fact]
    public async Task Refresh_without_a_refresh_token_reuses_the_unexpired_github_access_token()
    {
        var github = new CopilotAuthServer();
        var signIn = github.SignIn();
        var current = new ModelTokens
        {
            AccessToken = "copilot-old",
            RenewalAccessToken = "gho_still-valid",
            RenewalExpiresAt = DateTimeOffset.UtcNow.AddHours(1),
        };

        var refreshed = await signIn.Refresh(current, Token);

        refreshed.AccessToken.Should().Be("copilot-1");
        refreshed.RenewalAccessToken.Should().Be("gho_still-valid");
        github.TokenRequests.Should().BeEmpty();
        github.Requests.Single(request => request.Uri.AbsolutePath == "/copilot_internal/v2/token")
            .Headers["Authorization"].Should().Be("Bearer gho_still-valid");
    }

    [Fact]
    public async Task Refresh_without_a_refresh_token_ends_the_sign_in_after_the_github_token_expires()
    {
        var github = new CopilotAuthServer();
        var signIn = github.SignIn();
        var current = new ModelTokens
        {
            AccessToken = "copilot-old",
            RenewalAccessToken = "gho-expired",
            RenewalExpiresAt = DateTimeOffset.UtcNow.AddSeconds(-1),
        };

        var refreshing = () => signIn.Refresh(current, Token);

        await refreshing.Should().ThrowAsync<SignInEndedException>();
        github.Requests.Should().BeEmpty();
    }

    [Fact]
    public async Task Sign_out_is_local_only_and_sends_no_revocation_request()
    {
        var github = new CopilotAuthServer();
        var signIn = github.SignIn();

        await signIn.Revoke(
            new ModelTokens { AccessToken = "copilot-private", RenewalAccessToken = "gho-private" },
            Token);

        github.Requests.Should().BeEmpty();
    }

    [Fact]
    public async Task A_reload_cannot_bypass_https_validation_before_sign_in_sends_anything()
    {
        var settings = new ChangingOptions<CopilotPlanOptions>(new CopilotPlanOptions());
        var handler = new ScriptedHandler((_, _, _) =>
            Task.FromResult(ScriptedHandler.Json(HttpStatusCode.OK, """{"unused":true}""")));
        var signIn = new CopilotPlanSignIn(new FixtureHttpClientFactory(handler), settings, TimeProvider.System);
        settings.CurrentValue = new CopilotPlanOptions
        {
            TokenAddress = new Uri("http://github.example.test/token"),
        };

        var beginning = () => signIn.Begin(DeviceAttempt(), Token);

        var failure = await beginning.Should().ThrowAsync<ModelProviderException>();
        failure.Which.Message.Should().Contain(nameof(CopilotPlanOptions.TokenAddress));
        handler.Count.Should().Be(0);
    }

    #endregion

    #region Private Methods

    private static ModelSignInAttempt LoopbackAttempt() =>
        new(Guid.CreateVersion7(), "state", "verifier", "nonce", new Uri("http://127.0.0.1:1455/auth/callback"));

    private static ModelSignInAttempt DeviceAttempt() =>
        new(Guid.CreateVersion7(), "state", "verifier", "nonce", null);

    private static async Task<ModelSignInAttempt> Begun(CopilotPlanSignIn signIn)
    {
        var attempt = DeviceAttempt();
        var step = await signIn.Begin(attempt, Token);
        return attempt with { Begun = step.Kept };
    }

    #endregion
}
