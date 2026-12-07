namespace Drover.Server.Tests;

/// <summary>
/// Account flows that run while a browser still holds someone else's session cookie. The cookie check must not set
/// the request's user, or the flow answers 500 instead of doing its own work.
/// </summary>
public sealed class AccountFlowsWithAnotherCookieTests(PostgresServer postgres) : ServerTestBase(postgres)
{
    #region Properties

    protected override IReadOnlyDictionary<string, string?> Settings => new Dictionary<string, string?>(base.Settings)
    {
        ["Drover:Policy:Rules:OpenRegistration"] = "true",
        ["Drover:Policy:Rules:AllowPrivateAddresses"] = "false",
    };

    #endregion

    #region Public Methods

    /// <summary>
    /// Background loops take their own database locks. This class only answers account requests, so it starts
    /// without them and a stale cookie can clear the accounts without waiting on a sweeper.
    /// </summary>
    protected override void ConfigureServices(IServiceCollection services) =>
        TestHosts.WithoutHostedServices(services);

    [Fact]
    public async Task Sign_in_as_second_user_with_first_users_cookie_succeeds_and_keeps_first_session()
    {
        var first = await SeedPerson("alice");
        var second = await SeedPerson("bob");
        var alice = NewClient();
        (await alice.SignIn(first.Email, first.Password)).StatusCode.Should().Be(HttpStatusCode.OK);
        var before = await SessionRows(first.UserId);
        var browser = CopyOf(alice);

        var signedIn = await browser.SignIn(second.Email, second.Password);
        var session = await signedIn.Content.ReadFromJsonAsync<SessionResponse>(Token);
        var still = await (await alice.Get("/api/session")).Content.ReadFromJsonAsync<SessionResponse>(Token);

        signedIn.StatusCode.Should().Be(HttpStatusCode.OK);
        session!.UserId.Should().Be(second.UserId);
        still!.UserId.Should().Be(first.UserId);
        (await SessionRows(first.UserId)).Should().BeEquivalentTo(before);
    }

    [Fact]
    public async Task Wrong_password_with_another_users_cookie_returns_401_not_500()
    {
        var first = await SeedPerson("alice");
        var second = await SeedPerson("bob");
        var alice = NewClient();
        (await alice.SignIn(first.Email, first.Password)).StatusCode.Should().Be(HttpStatusCode.OK);
        var before = await SessionRows(first.UserId);

        var refused = await CopyOf(alice).SignIn(second.Email, "not-the-password-1");

        refused.StatusCode.Should().Be(HttpStatusCode.Unauthorized);
        (await alice.Get("/api/session")).StatusCode.Should().Be(HttpStatusCode.OK);
        (await SessionRows(first.UserId)).Should().BeEquivalentTo(before);
    }

    [Fact]
    public async Task Register_with_another_users_cookie_returns_201()
    {
        var first = await SeedPerson("alice");
        var alice = NewClient();
        (await alice.SignIn(first.Email, first.Password)).StatusCode.Should().Be(HttpStatusCode.OK);

        var created = await CopyOf(alice).Post(
            "/api/register",
            new RegisterRequest("newcomer@example.test", "Newcomer", NewPassword(), null));
        var session = await created.Content.ReadFromJsonAsync<SessionResponse>(Token);

        created.StatusCode.Should().Be(HttpStatusCode.Created);
        session!.Email.Should().Be("newcomer@example.test");
        (await alice.Get("/api/session")).StatusCode.Should().Be(HttpStatusCode.OK);
    }

    [Fact]
    public async Task Password_reset_with_another_users_cookie_ends_only_target_sessions()
    {
        var first = await SeedPerson("alice");
        var second = await SeedPerson("bob");
        var alice = NewClient();
        var bob = NewClient();
        (await alice.SignIn(first.Email, first.Password)).StatusCode.Should().Be(HttpStatusCode.OK);
        (await bob.SignIn(second.Email, second.Password)).StatusCode.Should().Be(HttpStatusCode.OK);
        var code = await IssueResetCode(second.Email);
        var replacement = NewPassword();

        var reset = await CopyOf(alice).Post(
            "/api/password-reset",
            new ResetPasswordRequest(second.Email, code, replacement));

        reset.StatusCode.Should().Be(HttpStatusCode.NoContent);
        (await alice.Get("/api/session")).StatusCode.Should().Be(HttpStatusCode.OK);
        (await bob.Get("/api/session")).StatusCode.Should().Be(HttpStatusCode.Unauthorized);
        (await SessionRows(second.UserId)).Should().BeEmpty();
        (await SessionRows(first.UserId)).Should().ContainSingle();
        (await NewClient().SignIn(second.Email, second.Password)).StatusCode.Should().Be(HttpStatusCode.Unauthorized);
        (await NewClient().SignIn(second.Email, replacement)).StatusCode.Should().Be(HttpStatusCode.OK);
    }

    [Fact]
    public async Task Setup_with_stale_cookie_returns_201()
    {
        var (client, _, _) = await SetUpFirstAccount("gone@example.test");
        var stale = client.Cookie("__Host-Drover.Session");
        await EmptyAccounts();
        var code = Services.GetRequiredService<SetupCode>().Display;

        (await client.Get("/api/setup")).StatusCode.Should().Be(HttpStatusCode.OK);

        // Rejecting the cookie signs that request out, so the old account's antiforgery token no longer matches.
        // A new token is issued with no session cookie, then the stale cookie is sent with setup.
        var browser = NewClient();
        (await browser.Get("/api/antiforgery")).EnsureSuccessStatusCode();
        browser.SetCookie("__Host-Drover.Session", stale!);
        var created = await browser.Post(
            "/api/setup",
            new SetupRequest("owner@example.test", "Owner", NewPassword(), code));

        created.StatusCode.Should().Be(HttpStatusCode.Created);
    }

    [Fact]
    public async Task Native_refresh_with_another_users_cookie_returns_200()
    {
        var first = await SeedPerson("alice");
        var second = await SeedPerson("bob");
        var alice = NewClient();
        var bob = NewClient();
        (await alice.SignIn(first.Email, first.Password)).StatusCode.Should().Be(HttpStatusCode.OK);
        (await bob.SignIn(second.Email, second.Password)).StatusCode.Should().Be(HttpStatusCode.OK);
        var tokens = await ReadTokens(await bob.Post("/api/native/session"));
        var browser = CopyOf(alice);

        var refreshed = await browser.PostWithoutToken("/api/native/refresh", new { tokens.RefreshToken });

        refreshed.StatusCode.Should().Be(HttpStatusCode.OK);
        (await alice.Get("/api/session")).StatusCode.Should().Be(HttpStatusCode.OK);
    }

    #endregion

    #region Private Methods

    private ApiClient CopyOf(ApiClient source)
    {
        var copy = NewClient();
        copy.TakeCookiesOf(source);
        return copy;
    }

    private async Task<string> IssueResetCode(string email)
    {
        await using var scope = Services.CreateAsyncScope();
        var code = await scope.ServiceProvider.GetRequiredService<PasswordService>().IssueResetCode(email, Token);
        return code!;
    }

    private async Task<SessionRow[]> SessionRows(Guid userId)
    {
        await using var scope = Services.CreateAsyncScope();
        scope.ServiceProvider.GetRequiredService<TenantContext>().SetUser(userId);
        await using var work = await scope.ServiceProvider.GetRequiredService<TenantScope>().Begin(Token);
        var db = scope.ServiceProvider.GetRequiredService<DroverDbContext>();
        var sessions = await db.UserSessions.ToListAsync(Token);
        await work.Commit(Token);
        return
        [
            .. sessions.Select(session => new SessionRow(
                session.Id,
                session.UserId,
                session.CreatedAt,
                session.LastSeenAt,
                session.FailedPasswordChanges)),
        ];
    }

    /// <summary>Removes every account so first-run setup is open again. The caller's cookie is left in place.</summary>
    private async Task EmptyAccounts()
    {
        await using var connection = new NpgsqlConnection(AdminConnectionString);
        await connection.OpenAsync(Token);
        await using var command = new NpgsqlCommand("TRUNCATE users CASCADE", connection);
        await command.ExecuteNonQueryAsync(Token);
    }

    private async Task<NativeTokens> ReadTokens(HttpResponseMessage response)
    {
        using (response)
        {
            response.EnsureSuccessStatusCode();
            return (await response.Content.ReadFromJsonAsync<NativeTokens>(Token))!;
        }
    }

    private sealed record SessionRow(
        Guid Id,
        Guid UserId,
        DateTimeOffset CreatedAt,
        DateTimeOffset LastSeenAt,
        int FailedPasswordChanges);

    private sealed record NativeTokens(string AccessToken, string RefreshToken)
    {
        public override string ToString() => nameof(NativeTokens);
    }

    #endregion
}
