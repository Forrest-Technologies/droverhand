namespace Drover.Server.Tests;

/// <summary>
/// A server that keeps each personal access token private to the person who pasted it (<c>GitTokens: Person</c>, as the
/// hosted preset sets). Real PostgreSQL, a git host in memory. The token reaches a bot's command only when that
/// person starts it, and no one else can read, change or disconnect it.
/// </summary>
public sealed class GitPersonalTokenTests(PostgresServer postgres) : ServerTestBase(postgres)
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
        [$"Drover:Policy:Rules:{nameof(DeploymentPolicy.GitTokens)}"] = nameof(GitTokenOwner.Person),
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

    #region Tests

    [Fact]
    public async Task A_token_is_named_private_to_its_person_and_the_overview_says_so()
    {
        var (client, spaceId, _) = await Admin("alice");

        var overview = await Read<GitOverview>(await client.Get(Git(spaceId)));
        var accountId = await ConnectWithToken(client, spaceId, "  Client work  ");
        var after = await Read<GitOverview>(await client.Get(Git(spaceId)));

        overview.PersonalAccessIsPrivate.Should().BeTrue();
        var account = after.Accounts.Should().ContainSingle().Which;
        account.Id.Should().Be(accountId);
        account.Label.Should().Be("Client work");
        account.IsPersonal.Should().BeTrue();
        account.UsesPersonalAccess.Should().BeTrue();
    }

    [Fact]
    public async Task Only_the_person_who_pasted_a_token_can_read_it_back_from_the_vault()
    {
        var (client, spaceId, _) = await Admin("alice");
        await ConnectWithToken(client, spaceId);
        var other = await SeedMember(spaceId, "bob", MembershipRole.Admin);

        (await GitTokenSecrets(spaceId, owners[spaceId])).Should().Be(1);
        (await GitTokenSecrets(spaceId, other.UserId)).Should().Be(0, "row-level security hides a private secret from every other person");
    }

    [Fact]
    public async Task A_bots_command_gets_a_token_only_when_the_person_who_pasted_it_starts_it()
    {
        var (client, spaceId, botId) = await Admin("alice");
        var accountId = await ConnectWithToken(client, spaceId);
        await Read<GitAccountResponse>(await client.Put($"{Git(spaceId)}/accounts/{accountId}/access", new SetGitAccessRequest([new GitBotAccessRequest(botId, "write", [])])));
        var other = await SeedMember(spaceId, "bob", MembershipRole.Admin);
        var asOther = await SignIn(other.Email, other.Password);

        await Read<SandboxCommandResponse>(await client.Post($"{Sandbox(spaceId, botId)}/commands", new SandboxCommandRequest("true")));
        var theirs = sandboxes.Commands.Last().Environment;
        await Read<SandboxCommandResponse>(await asOther.Post($"{Sandbox(spaceId, botId)}/commands", new SandboxCommandRequest("true")));
        var others = sandboxes.Commands.Last().Environment;

        theirs["DROVER_GIT_TOKEN_1"].Should().Be(FakeGitHost.ValidToken);
        others.Should().BeEmpty("the token is private to the person who pasted it");
        Logs.AllText().Should().NotContain(FakeGitHost.ValidToken);
    }

    [Fact]
    public async Task Another_admin_cannot_change_disconnect_or_look_inside_a_private_token_and_its_person_can()
    {
        var (client, spaceId, botId) = await Admin("alice");
        var accountId = await ConnectWithToken(client, spaceId);
        var other = await SeedMember(spaceId, "bob", MembershipRole.Admin);
        var asOther = await SignIn(other.Email, other.Password);

        var changed = await asOther.Put($"{Git(spaceId)}/accounts/{accountId}/access", new SetGitAccessRequest([new GitBotAccessRequest(botId, "write", [])]));
        var disconnected = await asOther.Delete($"{Git(spaceId)}/accounts/{accountId}");
        var looked = await asOther.Get($"{Git(spaceId)}/accounts/{accountId}/repositories");

        changed.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await Title(changed)).Should().Be(GitWords.NotYours);
        disconnected.StatusCode.Should().Be(HttpStatusCode.Forbidden);
        (await Title(disconnected)).Should().Be(GitWords.NotYours);
        looked.StatusCode.Should().NotBe(HttpStatusCode.OK);
        (await Title(looked)).Should().Contain("private to the person who connected it");
        (await GitTokenSecrets(spaceId, owners[spaceId])).Should().Be(1, "a refused disconnect leaves the token in place");

        var repositories = await Read<List<GitRepositoryResponse>>(await client.Get($"{Git(spaceId)}/accounts/{accountId}/repositories"));
        repositories.Should().NotBeEmpty();
        (await client.Delete($"{Git(spaceId)}/accounts/{accountId}")).StatusCode.Should().Be(HttpStatusCode.NoContent);
        (await GitTokenSecrets(spaceId, owners[spaceId])).Should().Be(0);
    }

    [Fact]
    public async Task Two_people_may_each_connect_the_same_account_with_their_own_token_but_not_twice()
    {
        var (client, spaceId, _) = await Admin("alice");
        var other = await SeedMember(spaceId, "bob", MembershipRole.Admin);
        var asOther = await SignIn(other.Email, other.Password);
        var first = await ConnectWithToken(client, spaceId);

        var seenByOther = await Read<GitTokenChecked>(await asOther.Post($"{Git(spaceId)}/token", new CheckGitTokenRequest(host.Kind, FakeGitHost.ValidToken)));
        var second = await Read<GitAccountResponse>(
            await asOther.Post($"{Git(spaceId)}/accounts", new ConnectGitAccountRequest(seenByOther.AttemptId, GitRules.TokenAccountId("barn-works"), "Bob's token")));
        var again = await Read<GitTokenChecked>(await client.Post($"{Git(spaceId)}/token", new CheckGitTokenRequest(host.Kind, FakeGitHost.ValidToken)));
        var repeated = await client.Post($"{Git(spaceId)}/accounts", new ConnectGitAccountRequest(again.AttemptId, GitRules.TokenAccountId("barn-works")));

        seenByOther.Accounts.Single(account => account.Id == "token:barn-works").Connected.Should().BeFalse("another person's private token does not count as this person's");
        second.Id.Should().NotBe(first);
        repeated.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await Title(repeated)).Should().Contain("already connected");
        again.Accounts.Single(account => account.Id == "token:barn-works").Connected.Should().BeTrue();
    }

    [Fact]
    public async Task A_name_that_is_too_long_or_has_a_line_break_is_refused_and_nothing_is_stored()
    {
        var (client, spaceId, _) = await Admin("alice");
        var checkedToken = await Read<GitTokenChecked>(await client.Post($"{Git(spaceId)}/token", new CheckGitTokenRequest(host.Kind, FakeGitHost.ValidToken)));

        var tooLong = await client.Post($"{Git(spaceId)}/accounts", new ConnectGitAccountRequest(checkedToken.AttemptId, GitRules.TokenAccountId("barn-works"), new string('a', GitRules.MaxLabelCharacters + 1)));
        var broken = await client.Post($"{Git(spaceId)}/accounts", new ConnectGitAccountRequest(checkedToken.AttemptId, GitRules.TokenAccountId("barn-works"), "two\nlines"));

        tooLong.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await Title(tooLong)).Should().Contain("at most 60 characters");
        broken.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await GitTokenSecrets(spaceId, owners[spaceId])).Should().Be(0);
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
        var connection = await Read<ModelConnectionSummary>(await client.Post(
            $"{Space(person.SpaceId)}/model-connections",
            new CreateModelConnectionRequest(ScriptedModelProvider.ConnectionKind, "For Helper", null, null, "scripted")));
        var bot = await Read<BotSummary>(await client.Post($"{Space(person.SpaceId)}/bots", new CreateBotRequest("Helper", "Answer briefly.", connection.Id, null)));
        var saved = await client.Put(
            $"{Space(person.SpaceId)}/bots/{bot.Id}/definition",
            new UpdateBotRequest(null, null, null, null, null, null, null, null, null, "private", new SandboxSettingsBody("off", [], null, Desktop: false), null, null));
        saved.StatusCode.Should().Be(HttpStatusCode.OK, await saved.Content.ReadAsStringAsync(Token));
        return (client, person.SpaceId, bot.Id);
    }

    private async Task<Guid> ConnectWithToken(ApiClient client, Guid spaceId, string? label = null)
    {
        var checkedToken = await Read<GitTokenChecked>(await client.Post($"{Git(spaceId)}/token", new CheckGitTokenRequest(host.Kind, FakeGitHost.ValidToken)));
        return (await Read<GitAccountResponse>(
            await client.Post($"{Git(spaceId)}/accounts", new ConnectGitAccountRequest(checkedToken.AttemptId, GitRules.TokenAccountId("barn-works"), label)))).Id;
    }

    private async Task<int> GitTokenSecrets(Guid spaceId, Guid userId)
    {
        await using var scope = Services.CreateAsyncScope();
        var tenant = scope.ServiceProvider.GetRequiredService<TenantContext>();
        tenant.Set(spaceId, userId);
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

    private static async Task<T> Read<T>(HttpResponseMessage response)
    {
        var body = await response.Content.ReadAsStringAsync(Token);
        response.IsSuccessStatusCode.Should().BeTrue($"{response.RequestMessage?.Method} {response.RequestMessage?.RequestUri?.AbsolutePath} {body}");
        return JsonSerializer.Deserialize<T>(body, JsonSerializerOptions.Web)!;
    }

    private static async Task<string?> Title(HttpResponseMessage response) =>
        (await response.Content.ReadFromJsonAsync<JsonElement>(Token)).GetProperty("title").GetString();

    #endregion
}
