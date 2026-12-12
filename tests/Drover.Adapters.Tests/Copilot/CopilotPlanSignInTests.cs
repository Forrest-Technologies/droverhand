namespace Drover.Adapters.Tests;

/// <summary>
/// Copilot-specific GitHub OAuth behaviour the shared suites do not cover: missing operator settings, slow-down,
/// a malformed verification address, and the GitHub-to-Copilot token exchange.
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
    public async Task Begin_without_a_client_id_names_the_setting_to_set()
    {
        var signIn = new CopilotAuthServer().SignIn(new CopilotPlanOptions());

        var beginning = () => signIn.Begin(ReturnAttempt(), Token);

        var failure = await beginning.Should().ThrowAsync<ModelProviderException>();
        failure.Which.Failure.Should().Be(ModelFailure.Rejected);
        failure.Which.Message.Should().Contain(CopilotPlanOptions.Section).And.Contain(nameof(CopilotPlanOptions.ClientId));
    }

    [Fact]
    public async Task A_browser_return_without_a_client_secret_is_refused_before_starting_oauth()
    {
        var github = new CopilotAuthServer();
        var signIn = github.SignIn(new CopilotPlanOptions { ClientId = CopilotAuthServer.TestClientId });
        var attempt = ReturnAttempt();

        var beginning = () => signIn.Begin(attempt, Token);

        var failure = await beginning.Should().ThrowAsync<ModelProviderException>();
        failure.Which.Failure.Should().Be(ModelFailure.Rejected);
        failure.Which.Message.Should().Contain(nameof(CopilotPlanOptions.ClientSecret));
        github.Requests.Should().BeEmpty();
    }

    [Fact]
    public async Task Changing_the_client_id_changes_what_begin_sends()
    {
        var github = new CopilotAuthServer();
        var options = new CopilotPlanOptions { ClientId = "Iv1.other-client", ClientSecret = CopilotAuthServer.TestClientSecret };
        var signIn = github.SignIn(options);

        await signIn.Begin(DeviceAttempt(), Token);

        github.Requests[0].Body.Should().Contain("client_id=Iv1.other-client");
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

    [Fact]
    public async Task A_device_flow_without_a_client_secret_is_refused_before_starting_oauth()
    {
        var github = new CopilotAuthServer();
        var signIn = github.SignIn(new CopilotPlanOptions { ClientId = CopilotAuthServer.TestClientId });

        var beginning = () => signIn.Begin(DeviceAttempt(), Token);

        var failure = await beginning.Should().ThrowAsync<ModelProviderException>();
        failure.Which.Message.Should().Contain(nameof(CopilotPlanOptions.ClientSecret));
        github.Requests.Should().BeEmpty();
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
    }

    [Fact]
    public async Task Revoke_sends_the_github_renewal_token_not_the_copilot_bearer()
    {
        var github = new CopilotAuthServer();
        var signIn = github.SignIn();

        await signIn.Revoke(
            new ModelTokens { AccessToken = "copilot-private", RenewalAccessToken = "gho-private" },
            Token);

        var revoked = github.Requests.Single(request => request.Method == HttpMethod.Delete);
        revoked.Uri.AbsolutePath.Should().Be(
            $"/applications/{Uri.EscapeDataString(CopilotAuthServer.TestClientId)}/grant");
        revoked.Body.Should().Contain("gho-private").And.NotContain("copilot-private");
        Convert.FromBase64String(revoked.Headers["Authorization"]["Basic ".Length..])
            .Should()
            .Equal(Encoding.ASCII.GetBytes(
                $"{CopilotAuthServer.TestClientId}:{CopilotAuthServer.TestClientSecret}"));
    }

    [Fact]
    public async Task Revoke_without_a_client_secret_fails_explicitly_before_sending_any_request()
    {
        var github = new CopilotAuthServer();
        var signIn = github.SignIn(new CopilotPlanOptions { ClientId = CopilotAuthServer.TestClientId });

        var revoking = () => signIn.Revoke(
            new ModelTokens { AccessToken = "copilot-private", RenewalAccessToken = "gho-private" },
            Token);

        var failure = await revoking.Should().ThrowAsync<ModelProviderException>();
        failure.Which.Message.Should().Contain(nameof(CopilotPlanOptions.ClientSecret));
        github.Requests.Should().BeEmpty();
    }

    [Fact]
    public async Task Revoke_escapes_the_client_id_in_the_exact_github_grant_path()
    {
        var github = new CopilotAuthServer();
        var signIn = github.SignIn(new CopilotPlanOptions
        {
            ClientId = "client/with space",
            ClientSecret = CopilotAuthServer.TestClientSecret,
        });

        await signIn.Revoke(
            new ModelTokens { AccessToken = "copilot-private", RenewalAccessToken = "gho-private" },
            Token);

        github.Requests.Single().Uri.AbsolutePath
            .Should().Be("/applications/client%2Fwith%20space/grant");
    }

    [Fact]
    public async Task A_non_success_revoke_response_is_reported_to_the_sign_out_caller()
    {
        var github = new CopilotAuthServer { RevokeStatus = HttpStatusCode.BadGateway };
        var signIn = github.SignIn();

        var revoking = () => signIn.Revoke(
            new ModelTokens { AccessToken = "copilot-private", RenewalAccessToken = "gho-private" },
            Token);

        var failure = await revoking.Should().ThrowAsync<ModelProviderException>();
        failure.Which.HttpStatus.Should().Be((int)HttpStatusCode.BadGateway);
        github.Requests.Should().ContainSingle(request => request.Method == HttpMethod.Delete);
    }

    [Fact]
    public async Task An_http_revocation_timeout_is_reported_for_local_retirement_to_handle()
    {
        var github = new CopilotAuthServer { RevokeTimeout = true };
        var signIn = github.SignIn();

        var revoking = () => signIn.Revoke(
            new ModelTokens { AccessToken = "copilot-private", RenewalAccessToken = "gho-private" },
            Token);

        await revoking.Should().ThrowAsync<TaskCanceledException>();
        github.Requests.Should().ContainSingle(request => request.Method == HttpMethod.Delete);
    }

    [Fact]
    public async Task A_reload_cannot_bypass_https_validation_before_sign_in_sends_anything()
    {
        var settings = new ChangingOptions<CopilotPlanOptions>(new CopilotPlanOptions
        {
            ClientId = CopilotAuthServer.TestClientId,
            ClientSecret = CopilotAuthServer.TestClientSecret,
        });
        var handler = new ScriptedHandler((_, _, _) =>
            Task.FromResult(ScriptedHandler.Json(HttpStatusCode.OK, """{"unused":true}""")));
        var signIn = new CopilotPlanSignIn(new FixtureHttpClientFactory(handler), settings, TimeProvider.System);
        settings.CurrentValue = new CopilotPlanOptions
        {
            ClientId = CopilotAuthServer.TestClientId,
            ClientSecret = CopilotAuthServer.TestClientSecret,
            TokenAddress = new Uri("http://github.example.test/token"),
        };

        var beginning = () => signIn.Begin(ReturnAttempt(), Token);

        var failure = await beginning.Should().ThrowAsync<ModelProviderException>();
        failure.Which.Message.Should().Contain(nameof(CopilotPlanOptions.TokenAddress));
        handler.Count.Should().Be(0);
    }

    #endregion

    #region Private Methods

    private static ModelSignInAttempt ReturnAttempt() =>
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
