namespace Drover.Server.Tests;

/// <summary>
/// Git setup over real PostgreSQL with a git host in memory: a person signs in, connects an account, and gives bots
/// access; a bot's sandbox command then holds exactly that access and nothing else. No credential or sign-in code
/// reaches a response, a log line, an audit row, or a command's shown output.
/// </summary>
public sealed class GitApiTests(PostgresServer postgres) : ServerTestBase(postgres)
{
    #region Private Fields

    private readonly MemorySandboxProvider sandboxes = new();

    private readonly FakeGitHost host = new();

    private readonly Dictionary<Guid, Guid> owners = [];

    private ScriptedModelProvider? model;

    #endregion

    #region Overrides

    protected override IReadOnlyDictionary<string, string?> Settings => new Dictionary<string, string?>(base.Settings)
    {
        [$"Drover:Policy:Rules:{nameof(DeploymentPolicy.MaxGitAccountsPerSpace)}"] = "1",
    };

    protected override void ConfigureServices(IServiceCollection services)
    {
        services.AddSingleton<IModelClientProvider>(_ => model ??= new ScriptedModelProvider(new ScriptedModel()));
        services.AddSingleton<ISandboxProvider>(sandboxes);
        services.AddSandboxTools();
        services.RemoveAll<IGitHost>();
        services.AddSingleton<IGitHost>(host);
    }

    #endregion

    #region Connecting

    [Fact]
    public async Task An_admin_signs_in_connects_an_account_and_gives_a_bot_write_access_to_one_repository()
    {
        var (client, spaceId, botId) = await Admin("alice");
        List<string> bodies = [];

        var overview = await Read<GitOverview>(await client.Get(Git(spaceId)), bodies);
        var started = await Read<GitSignInStarted>(await client.Post($"{Git(spaceId)}/sign-in", new StartGitSignInRequest(host.Kind)), bodies);
        var progress = await Read<GitSignInProgress>(await client.Get($"{Git(spaceId)}/sign-in/{started.AttemptId}"), bodies);
        var connected = await Read<GitAccountResponse>(await client.Post($"{Git(spaceId)}/accounts", new ConnectGitAccountRequest(started.AttemptId, "101")), bodies);
        var again = await Read<GitSignInProgress>(await client.Get($"{Git(spaceId)}/sign-in/{started.AttemptId}"), bodies);
        var given = await Read<GitAccountResponse>(
            await client.Put($"{Git(spaceId)}/accounts/{connected.Id}/access", new SetGitAccessRequest([new GitBotAccessRequest(botId, "write", ["Website.git"])])),
            bodies);
        var repositories = await Read<List<GitRepositoryResponse>>(await client.Get($"{Git(spaceId)}/accounts/{connected.Id}/repositories"), bodies);
        var forBot = await Read<List<BotGitAccessResponse>>(await client.Get($"{Space(spaceId)}/bots/{botId}/git"), bodies);

        overview.Hosts.Should().ContainSingle(found => found.Kind == host.Kind && found.SetupProblem == null);
        overview.Accounts.Should().BeEmpty();
        started.UserCode.Should().Be("ABCD-1234");
        progress.State.Should().Be("done");
        progress.Accounts.Should().ContainSingle().Which.Should().Be(new GitSignInAccount("101", "barn-works", "organization", false));
        again.Accounts.Single().Connected.Should().BeTrue();
        connected.Login.Should().Be("barn-works");
        given.Bots.Should().ContainSingle().Which.Should().BeEquivalentTo(new GitBotAccessResponse(botId, "Helper", "write", ["website"]));
        repositories.Select(repository => repository.Name).Should().Equal("api", "website");
        forBot.Should().ContainSingle().Which.Should().BeEquivalentTo(new BotGitAccessResponse(host.Kind, "Test host", "barn-works", "write", ["website"]));
        bodies.Should().AllSatisfy(body => body.Should().NotContain(FakeGitHost.DeviceCode));
        var audit = await AuditText(spaceId);
        audit.Should().Contain("git_account.connected").And.Contain("git_account.access_changed");
    }

    [Fact]
    public async Task A_bots_command_holds_its_own_access_and_its_output_never_shows_the_credential()
    {
        var (client, spaceId, botId) = await Admin("alice");
        var accountId = await Connect(client, spaceId);
        await Read<GitAccountResponse>(await client.Put($"{Git(spaceId)}/accounts/{accountId}/access", new SetGitAccessRequest([new GitBotAccessRequest(botId, "read", [])])));

        var ran = await Read<SandboxCommandResponse>(await client.Post($"{Sandbox(spaceId, botId)}/commands", new SandboxCommandRequest("printenv DROVER_GIT_TOKEN_1")));

        var request = host.Requests.Should().ContainSingle().Subject;
        request.Should().BeEquivalentTo(new GitCredentialRequest("101", [], GitAccessLevel.Read));
        var token = host.Issued.Single().Password;
        var environment = sandboxes.Commands.Last().Environment;
        environment["DROVER_GIT_TOKEN_1"].Should().Be(token);
        environment.Should().ContainKey("GIT_CONFIG_COUNT");
        environment.Values.Should().Contain(value => value.Contains("git.example.test/barn-works)", StringComparison.Ordinal));
        ran.Stdout.Should().NotContain(token).And.Contain(Redactor.Mark);
        Logs.AllText().Should().NotContain(token).And.NotContain(FakeGitHost.DeviceCode);
        (await AuditText(spaceId)).Should().NotContain(token);
    }

    [Fact]
    public async Task A_credential_is_reused_while_fresh_and_access_taken_away_ends_at_the_next_command()
    {
        var (client, spaceId, botId) = await Admin("alice");
        var accountId = await Connect(client, spaceId);
        var access = $"{Git(spaceId)}/accounts/{accountId}/access";
        await Read<GitAccountResponse>(await client.Put(access, new SetGitAccessRequest([new GitBotAccessRequest(botId, "write", ["api"])])));

        await Read<SandboxCommandResponse>(await client.Post($"{Sandbox(spaceId, botId)}/commands", new SandboxCommandRequest("true")));
        await Read<SandboxCommandResponse>(await client.Post($"{Sandbox(spaceId, botId)}/commands", new SandboxCommandRequest("true")));
        host.Requests.Should().ContainSingle("a fresh credential is reused");

        await Read<GitAccountResponse>(await client.Put(access, new SetGitAccessRequest([])));
        await Read<SandboxCommandResponse>(await client.Post($"{Sandbox(spaceId, botId)}/commands", new SandboxCommandRequest("true")));
        sandboxes.Commands.Last().Environment.Should().BeEmpty();

        await Read<GitAccountResponse>(await client.Put(access, new SetGitAccessRequest([new GitBotAccessRequest(botId, "read", [])])));
        (await client.Delete($"{Git(spaceId)}/accounts/{accountId}")).StatusCode.Should().Be(HttpStatusCode.NoContent);
        await Read<SandboxCommandResponse>(await client.Post($"{Sandbox(spaceId, botId)}/commands", new SandboxCommandRequest("true")));
        sandboxes.Commands.Last().Environment.Should().BeEmpty();
        (await AuditText(spaceId)).Should().Contain("git_account.disconnected");
    }

    [Fact]
    public async Task A_bot_without_access_gets_nothing_while_another_bot_in_the_space_has_access()
    {
        var (client, spaceId, botId) = await Admin("alice");
        var otherBotId = await NewBot(client, spaceId, "Other");
        var accountId = await Connect(client, spaceId);
        await Read<GitAccountResponse>(await client.Put($"{Git(spaceId)}/accounts/{accountId}/access", new SetGitAccessRequest([new GitBotAccessRequest(botId, "write", [])])));

        await Read<SandboxCommandResponse>(await client.Post($"{Sandbox(spaceId, otherBotId)}/commands", new SandboxCommandRequest("true")));

        sandboxes.Commands.Last().Environment.Should().BeEmpty();
        host.Requests.Should().BeEmpty();
        (await Read<List<BotGitAccessResponse>>(await client.Get($"{Space(spaceId)}/bots/{otherBotId}/git"))).Should().BeEmpty();
    }

    #endregion

    #region Personal Access Tokens

    [Fact]
    public async Task A_token_connects_accounts_and_a_bots_command_gets_the_token_itself_which_is_never_shown_or_logged()
    {
        var (client, spaceId, botId) = await Admin("alice");
        List<string> bodies = [];

        var checkedToken = await Read<GitTokenChecked>(await client.Post($"{Git(spaceId)}/token", new CheckGitTokenRequest(host.Kind, FakeGitHost.ValidToken)), bodies);
        var connected = await Read<GitAccountResponse>(
            await client.Post($"{Git(spaceId)}/accounts", new ConnectGitAccountRequest(checkedToken.AttemptId, GitRules.TokenAccountId("barn-works"))),
            bodies);
        var given = await Read<GitAccountResponse>(
            await client.Put($"{Git(spaceId)}/accounts/{connected.Id}/access", new SetGitAccessRequest([new GitBotAccessRequest(botId, "write", [])])),
            bodies);
        var repositories = await Read<List<GitRepositoryResponse>>(await client.Get($"{Git(spaceId)}/accounts/{connected.Id}/repositories"), bodies);
        var overview = await Read<GitOverview>(await client.Get(Git(spaceId)), bodies);
        var ran = await Read<SandboxCommandResponse>(await client.Post($"{Sandbox(spaceId, botId)}/commands", new SandboxCommandRequest("printenv DROVER_GIT_TOKEN_1")));

        checkedToken.Accounts.Select(account => (account.Id, account.Login, account.Kind, account.Connected))
            .Should().Equal(("token:barn-works", "barn-works", "organization", false), ("token:alice", "alice", "user", false));
        connected.UsesPersonalAccess.Should().BeTrue();
        connected.Login.Should().Be("barn-works");
        given.Bots.Should().ContainSingle().Which.Should().BeEquivalentTo(new GitBotAccessResponse(botId, "Helper", "write", []));
        repositories.Select(repository => repository.Name).Should().Equal("barn-works-api");
        overview.Hosts.Single().AcceptsPersonalAccess.Should().BeTrue();
        host.Requests.Should().BeEmpty("a token is the credential: no host is asked to issue one");
        host.TokensSeen.Should().Contain(FakeGitHost.ValidToken, "repositories are listed with the token, not the app");
        var environment = sandboxes.Commands.Last().Environment;
        environment["DROVER_GIT_TOKEN_1"].Should().Be(FakeGitHost.ValidToken);
        environment["DROVER_GIT_USER_1"].Should().Be("barn-works");
        ran.Stdout.Should().NotContain(FakeGitHost.ValidToken).And.Contain(Redactor.Mark);
        bodies.Should().AllSatisfy(body => body.Should().NotContain(FakeGitHost.ValidToken));
        Logs.AllText().Should().NotContain(FakeGitHost.ValidToken);
        (await AuditText(spaceId)).Should().NotContain(FakeGitHost.ValidToken).And.Contain("git_account.connected");
        (await GitTokenSecrets(spaceId)).Should().Be(1);
    }

    [Fact]
    public async Task Disconnecting_a_token_account_deletes_its_secret_and_the_bot_gets_nothing_at_its_next_command()
    {
        var (client, spaceId, botId) = await Admin("alice");
        var accountId = await ConnectWithToken(client, spaceId);
        await Read<GitAccountResponse>(await client.Put($"{Git(spaceId)}/accounts/{accountId}/access", new SetGitAccessRequest([new GitBotAccessRequest(botId, "write", [])])));

        (await client.Delete($"{Git(spaceId)}/accounts/{accountId}")).StatusCode.Should().Be(HttpStatusCode.NoContent);
        await Read<SandboxCommandResponse>(await client.Post($"{Sandbox(spaceId, botId)}/commands", new SandboxCommandRequest("true")));

        (await GitTokenSecrets(spaceId)).Should().Be(0, "the token is deleted with its account");
        sandboxes.Commands.Last().Environment.Should().BeEmpty();
    }

    [Fact]
    public async Task A_token_the_space_shares_is_named_and_any_admin_may_disconnect_it()
    {
        var (client, spaceId, _) = await Admin("alice");
        var other = await SeedMember(spaceId, "bob", MembershipRole.Admin);
        var asOther = await SignIn(other.Email, other.Password);
        var checkedToken = await Read<GitTokenChecked>(await client.Post($"{Git(spaceId)}/token", new CheckGitTokenRequest(host.Kind, FakeGitHost.ValidToken)));

        var connected = await Read<GitAccountResponse>(
            await client.Post($"{Git(spaceId)}/accounts", new ConnectGitAccountRequest(checkedToken.AttemptId, GitRules.TokenAccountId("barn-works"), "Shared deploy token")));
        var overview = await Read<GitOverview>(await asOther.Get(Git(spaceId)));

        connected.Label.Should().Be("Shared deploy token");
        connected.IsPersonal.Should().BeFalse("on a self-hosted server a token belongs to the space");
        overview.PersonalAccessIsPrivate.Should().BeFalse();
        (await asOther.Delete($"{Git(spaceId)}/accounts/{connected.Id}")).StatusCode.Should().Be(HttpStatusCode.NoContent);
        (await GitTokenSecrets(spaceId)).Should().Be(0);
    }

    public static TheoryData<string, string?, IReadOnlyList<string>?> AccessATokenCannotNarrow() => new()
    {
        { "read", "read", [] },
        { "chosen repositories", "write", ["website"] },
    };

    [Theory]
    [MemberData(nameof(AccessATokenCannotNarrow))]
    public async Task A_token_account_refuses_an_access_the_host_cannot_enforce(string what, string? level, IReadOnlyList<string>? repositories)
    {
        var (client, spaceId, botId) = await Admin("alice");
        var accountId = await ConnectWithToken(client, spaceId);

        var refused = await client.Put($"{Git(spaceId)}/accounts/{accountId}/access", new SetGitAccessRequest([new GitBotAccessRequest(botId, level, repositories)]));

        refused.StatusCode.Should().Be(HttpStatusCode.BadRequest, what);
        (await Title(refused)).Should().Be(GitAccountService.TokenAccessProblem);
    }

    [Fact]
    public async Task A_token_the_host_does_not_accept_a_blank_one_and_a_host_without_tokens_are_refused_with_sentences()
    {
        var (client, spaceId, _) = await Admin("alice");

        var wrong = await client.Post($"{Git(spaceId)}/token", new CheckGitTokenRequest(host.Kind, "not-the-token"));
        var blank = await client.Post($"{Git(spaceId)}/token", new CheckGitTokenRequest(host.Kind, "  "));
        var spaced = await client.Post($"{Git(spaceId)}/token", new CheckGitTokenRequest(host.Kind, "two words"));
        var unknown = await client.Post($"{Git(spaceId)}/token", new CheckGitTokenRequest("nowhere", FakeGitHost.ValidToken));
        host.AcceptsTokens = false;
        var refusing = await client.Post($"{Git(spaceId)}/token", new CheckGitTokenRequest(host.Kind, FakeGitHost.ValidToken));

        (await Title(wrong)).Should().Be("The test host did not accept that token.");
        (await Title(blank)).Should().Be("Paste a personal access token.");
        (await Title(spaced)).Should().Contain("no spaces");
        (await Title(unknown)).Should().Contain("does not accept personal access tokens");
        (await Title(refusing)).Should().Contain("does not accept personal access tokens");
        new[] { wrong, blank, spaced, unknown, refusing }.Should().OnlyContain(response => response.StatusCode == HttpStatusCode.BadRequest);
        (await Read<GitOverview>(await client.Get(Git(spaceId)))).Accounts.Should().BeEmpty();
    }

    [Fact]
    public async Task A_token_check_belongs_to_the_person_who_made_it_and_only_owners_and_admins_may_make_one()
    {
        var (client, spaceId, _) = await Admin("alice");
        var admin = await SeedMember(spaceId, "admin", MembershipRole.Admin);
        var asAdmin = await SignIn(admin.Email, admin.Password);
        var member = await SeedMember(spaceId, "member", MembershipRole.Member);
        var asMember = await SignIn(member.Email, member.Password);
        var checkedToken = await Read<GitTokenChecked>(await client.Post($"{Git(spaceId)}/token", new CheckGitTokenRequest(host.Kind, FakeGitHost.ValidToken)));

        var taken = await asAdmin.Post($"{Git(spaceId)}/accounts", new ConnectGitAccountRequest(checkedToken.AttemptId, GitRules.TokenAccountId("barn-works")));
        var forged = await client.Post($"{Git(spaceId)}/accounts", new ConnectGitAccountRequest(checkedToken.AttemptId, "token:someone-else"));

        taken.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await Title(taken)).Should().Contain("Sign in again");
        forged.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await asMember.Post($"{Git(spaceId)}/token", new CheckGitTokenRequest(host.Kind, FakeGitHost.ValidToken))).StatusCode.Should().Be(HttpStatusCode.Forbidden);
        (await GitTokenSecrets(spaceId)).Should().Be(0, "nothing was stored for a connection that was refused");
    }

    #endregion

    #region Who May

    [Fact]
    public async Task Only_owners_and_admins_manage_git_and_a_member_reads_only_what_a_bot_is_given()
    {
        var (client, spaceId, botId) = await Admin("alice");
        var accountId = await Connect(client, spaceId);
        var member = await SeedMember(spaceId, "member", MembershipRole.Member);
        var asMember = await SignIn(member.Email, member.Password);
        var bob = await SeedPerson("bob");
        var asBob = await SignIn(bob.Email, bob.Password);

        (await asMember.Get(Git(spaceId))).StatusCode.Should().Be(HttpStatusCode.Forbidden);
        (await asMember.Post($"{Git(spaceId)}/sign-in", new StartGitSignInRequest(host.Kind))).StatusCode.Should().Be(HttpStatusCode.Forbidden);
        (await asMember.Put($"{Git(spaceId)}/accounts/{accountId}/access", new SetGitAccessRequest([]))).StatusCode.Should().Be(HttpStatusCode.Forbidden);
        (await asMember.Delete($"{Git(spaceId)}/accounts/{accountId}")).StatusCode.Should().Be(HttpStatusCode.Forbidden);
        (await asMember.Get($"{Git(spaceId)}/accounts/{accountId}/repositories")).StatusCode.Should().Be(HttpStatusCode.Forbidden);
        (await asMember.Get($"{Space(spaceId)}/bots/{botId}/git")).StatusCode.Should().Be(HttpStatusCode.OK);
        (await asBob.Get(Git(spaceId))).StatusCode.Should().Be(HttpStatusCode.NotFound);
        (await asBob.Delete($"{Git(bob.SpaceId)}/accounts/{accountId}")).StatusCode.Should().Be(HttpStatusCode.NotFound, "another space's account is not found");
        (await asBob.Get($"{Git(bob.SpaceId)}/accounts/{accountId}/repositories")).StatusCode.Should().Be(HttpStatusCode.NotFound);
    }

    [Fact]
    public async Task A_sign_in_belongs_to_the_person_who_started_it()
    {
        var (client, spaceId, _) = await Admin("alice");
        var admin = await SeedMember(spaceId, "admin", MembershipRole.Admin);
        var asAdmin = await SignIn(admin.Email, admin.Password);
        var started = await Read<GitSignInStarted>(await client.Post($"{Git(spaceId)}/sign-in", new StartGitSignInRequest(host.Kind)));
        await Read<GitSignInProgress>(await client.Get($"{Git(spaceId)}/sign-in/{started.AttemptId}"));

        (await asAdmin.Get($"{Git(spaceId)}/sign-in/{started.AttemptId}")).StatusCode.Should().Be(HttpStatusCode.NotFound);
        var taken = await asAdmin.Post($"{Git(spaceId)}/accounts", new ConnectGitAccountRequest(started.AttemptId, "101"));

        taken.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await Title(taken)).Should().Contain("Sign in again");
    }

    #endregion

    #region Refused

    [Fact]
    public async Task An_account_the_sign_in_did_not_find_cannot_be_connected()
    {
        var (client, spaceId, _) = await Admin("alice");
        var started = await Read<GitSignInStarted>(await client.Post($"{Git(spaceId)}/sign-in", new StartGitSignInRequest(host.Kind)));
        await Read<GitSignInProgress>(await client.Get($"{Git(spaceId)}/sign-in/{started.AttemptId}"));

        var forged = await client.Post($"{Git(spaceId)}/accounts", new ConnectGitAccountRequest(started.AttemptId, "999"));

        forged.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await Read<GitOverview>(await client.Get(Git(spaceId)))).Accounts.Should().BeEmpty();
    }

    [Fact]
    public async Task The_space_limit_and_a_second_connection_of_one_account_are_refused_with_sentences()
    {
        var (client, spaceId, _) = await Admin("alice");
        await Connect(client, spaceId);
        host.Accounts = [new("101", "barn-works", GitAccountKind.Organization), new("202", "hay-loft", GitAccountKind.User)];
        var started = await Read<GitSignInStarted>(await client.Post($"{Git(spaceId)}/sign-in", new StartGitSignInRequest(host.Kind)));
        await Read<GitSignInProgress>(await client.Get($"{Git(spaceId)}/sign-in/{started.AttemptId}"));

        var twice = await client.Post($"{Git(spaceId)}/accounts", new ConnectGitAccountRequest(started.AttemptId, "101"));
        var over = await client.Post($"{Git(spaceId)}/accounts", new ConnectGitAccountRequest(started.AttemptId, "202"));

        (await Title(twice)).Should().Be("barn-works is already connected.");
        (await Title(over)).Should().Contain("This space can connect up to 1 Git accounts. Disconnect one first.");
    }

    public static TheoryData<string, string?, IReadOnlyList<string>?, string> RefusedAccess() => new()
    {
        { "unknown access", "admin", null, "Choose read or write access." },
        { "no access word", null, null, "Choose read or write access." },
        { "a path for a name", "read", ["other/website"], "not a repository name" },
        { "a shell word for a name", "read", ["$(id)"], "not a repository name" },
        { "too many repositories", "read", [.. Enumerable.Range(0, GitRules.MaxRepositories + 1).Select(index => $"repo-{index}")], "at most" },
    };

    [Theory]
    [MemberData(nameof(RefusedAccess))]
    public async Task Access_that_cannot_be_given_is_refused_with_a_sentence(string what, string? level, IReadOnlyList<string>? repositories, string expected)
    {
        var (client, spaceId, botId) = await Admin("alice");
        var accountId = await Connect(client, spaceId);

        var refused = await client.Put($"{Git(spaceId)}/accounts/{accountId}/access", new SetGitAccessRequest([new GitBotAccessRequest(botId, level, repositories)]));

        refused.StatusCode.Should().Be(HttpStatusCode.BadRequest, what);
        (await Title(refused)).Should().Contain(expected);
    }

    [Fact]
    public async Task A_bot_from_another_space_cannot_be_given_access()
    {
        var (client, spaceId, _) = await Admin("alice");
        var (bobClient, bobSpaceId, bobBotId) = await Admin("bob");
        var accountId = await Connect(client, spaceId);

        var refused = await client.Put($"{Git(spaceId)}/accounts/{accountId}/access", new SetGitAccessRequest([new GitBotAccessRequest(bobBotId, "read", [])]));

        refused.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await Title(refused)).Should().Contain("not in this space");
        (await Read<GitOverview>(await bobClient.Get(Git(bobSpaceId)))).Accounts.Should().BeEmpty();
    }

    [Fact]
    public async Task A_host_the_operator_has_not_set_up_says_what_is_missing()
    {
        host.SetupProblem = "This server has no app for the test host yet.";
        var (client, spaceId, _) = await Admin("alice");

        var overview = await Read<GitOverview>(await client.Get(Git(spaceId)));
        var start = await client.Post($"{Git(spaceId)}/sign-in", new StartGitSignInRequest(host.Kind));

        overview.Hosts.Single().SetupProblem.Should().Be(host.SetupProblem);
        start.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await Title(start)).Should().Be(host.SetupProblem);
    }

    #endregion

    #region Private Methods

    private static string Space(Guid spaceId) => $"/api/spaces/{spaceId}";

    private static string Git(Guid spaceId) => $"{Space(spaceId)}/git";

    private static string Sandbox(Guid spaceId, Guid botId) => $"{Space(spaceId)}/bots/{botId}/sandbox";

    private async Task<(ApiClient Client, Guid SpaceId, Guid BotId)> Admin(string name)
    {
        var person = await SeedPerson(name);
        var client = await SignIn(person.Email, person.Password);
        owners[person.SpaceId] = person.UserId;
        return (client, person.SpaceId, await NewBot(client, person.SpaceId));
    }

    private static async Task<Guid> NewBot(ApiClient client, Guid spaceId, string name = "Helper")
    {
        var connection = await Read<ModelConnectionSummary>(await client.Post(
            $"{Space(spaceId)}/model-connections",
            new CreateModelConnectionRequest(ScriptedModelProvider.ConnectionKind, $"For {name}", null, null, "scripted")));
        var bot = await Read<BotSummary>(await client.Post($"{Space(spaceId)}/bots", new CreateBotRequest(name, "Answer briefly.", connection.Id, null)));
        var saved = await client.Put(
            $"{Space(spaceId)}/bots/{bot.Id}/definition",
            new UpdateBotRequest(null, null, null, null, null, null, null, null, null, "private", new SandboxSettingsBody("off", [], null, Desktop: false), null, null));
        saved.StatusCode.Should().Be(HttpStatusCode.OK, await saved.Content.ReadAsStringAsync(Token));
        return bot.Id;
    }

    private async Task<Guid> Connect(ApiClient client, Guid spaceId)
    {
        var started = await Read<GitSignInStarted>(await client.Post($"{Git(spaceId)}/sign-in", new StartGitSignInRequest(host.Kind)));
        await Read<GitSignInProgress>(await client.Get($"{Git(spaceId)}/sign-in/{started.AttemptId}"));
        return (await Read<GitAccountResponse>(await client.Post($"{Git(spaceId)}/accounts", new ConnectGitAccountRequest(started.AttemptId, "101")))).Id;
    }

    private async Task<Guid> ConnectWithToken(ApiClient client, Guid spaceId)
    {
        var checkedToken = await Read<GitTokenChecked>(await client.Post($"{Git(spaceId)}/token", new CheckGitTokenRequest(host.Kind, FakeGitHost.ValidToken)));
        return (await Read<GitAccountResponse>(
            await client.Post($"{Git(spaceId)}/accounts", new ConnectGitAccountRequest(checkedToken.AttemptId, GitRules.TokenAccountId("barn-works"))))).Id;
    }

    private async Task<int> GitTokenSecrets(Guid spaceId)
    {
        await using var scope = Services.CreateAsyncScope();
        var tenant = scope.ServiceProvider.GetRequiredService<TenantContext>();
        tenant.Set(spaceId, owners[spaceId]);
        await using var transaction = await scope.ServiceProvider.GetRequiredService<TenantScope>().Begin(Token);
        var count = await scope.ServiceProvider.GetRequiredService<DroverDbContext>().Secrets.AsNoTracking()
            .CountAsync(secret => secret.Kind == SecretKind.GitToken, Token);
        await transaction.Commit(Token);
        return count;
    }

    private async Task<ApiClient> SignIn(string email, string password)
    {
        var client = NewClient();
        (await client.SignIn(email, password)).EnsureSuccessStatusCode();
        return client;
    }

    private static async Task<T> Read<T>(HttpResponseMessage response, List<string>? bodies = null)
    {
        var body = await response.Content.ReadAsStringAsync(Token);
        response.IsSuccessStatusCode.Should().BeTrue($"{response.RequestMessage?.Method} {response.RequestMessage?.RequestUri?.AbsolutePath} {body}");
        bodies?.Add(body);
        return JsonSerializer.Deserialize<T>(body, JsonSerializerOptions.Web)!;
    }

    private static async Task<string?> Title(HttpResponseMessage response) =>
        (await response.Content.ReadFromJsonAsync<JsonElement>(Token)).GetProperty("title").GetString();

    private async Task<string> AuditText(Guid spaceId)
    {
        await using var scope = Services.CreateAsyncScope();
        var tenant = scope.ServiceProvider.GetRequiredService<TenantContext>();
        tenant.Set(spaceId, owners[spaceId]);
        await using var transaction = await scope.ServiceProvider.GetRequiredService<TenantScope>().Begin(Token);
        var entries = await scope.ServiceProvider.GetRequiredService<DroverDbContext>().AuditLog.AsNoTracking().ToListAsync(Token);
        await transaction.Commit(Token);
        return string.Join("\n", entries.Select(entry => $"{entry.Action} {entry.Data.GetRawText()}"));
    }

    #endregion
}
