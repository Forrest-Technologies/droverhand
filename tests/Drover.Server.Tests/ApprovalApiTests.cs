namespace Drover.Server.Tests;

/// <summary>
/// The space's approval level and a bot's own, through the HTTP API over real PostgreSQL: every member reads the
/// space's level and only owners and admins change it, an unknown level is refused in words, every change is in the
/// audit log, and a locked space refuses a bot looser than itself.
/// </summary>
public sealed class ApprovalApiTests(PostgresServer postgres) : ServerTestBase(postgres)
{
    #region Overrides

    protected override void ConfigureServices(IServiceCollection services) =>
        services.AddSingleton<IModelClientProvider>(_ => new ScriptedModelProvider(new ScriptedModel()));

    #endregion

    #region Space Level

    [Fact]
    public async Task A_member_reads_the_level_and_cannot_change_it_while_an_admin_can()
    {
        var owner = await SeedPerson("owner");
        var admin = await SeedMember(owner.SpaceId, "admin", MembershipRole.Admin);
        var member = await SeedMember(owner.SpaceId, "member", MembershipRole.Member);
        var asAdmin = await SignIn(admin.Email, admin.Password);
        var asMember = await SignIn(member.Email, member.Password);
        var route = $"{Space(owner.SpaceId)}/approvals";

        var first = await GetFor<SpaceApprovalsResponse>(asMember, route);
        var denied = await asMember.Put(route, new SetSpaceApprovalsRequest("never", false));
        var saved = await PutFor<SpaceApprovalsResponse>(asAdmin, route, new SetSpaceApprovalsRequest("never", true));
        var read = await GetFor<SpaceApprovalsResponse>(asMember, route);

        first.Should().BeEquivalentTo(new SpaceApprovalsResponse("writes", false, ["writes", "purchases", "never"], "writes"));
        denied.StatusCode.Should().Be(HttpStatusCode.Forbidden);
        saved.Should().BeEquivalentTo(new SpaceApprovalsResponse("never", true, ["writes", "purchases", "never"], "never"));
        read.Should().BeEquivalentTo(saved);
    }

    [Fact]
    public async Task An_unknown_level_is_refused_in_words_and_nothing_changes()
    {
        var owner = await SeedPerson("owner");
        var client = await SignIn(owner);
        var route = $"{Space(owner.SpaceId)}/approvals";

        var refused = await client.Put(route, new SetSpaceApprovalsRequest("sometimes", false));
        var read = await GetFor<SpaceApprovalsResponse>(client, route);

        refused.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await Title(refused)).Should().Be(ApprovalLevelService.UnknownLevel);
        read.Level.Should().Be("writes");
    }

    [Fact]
    public async Task Every_change_to_the_level_is_in_the_audit_log_and_a_save_that_changes_nothing_is_not()
    {
        var owner = await SeedPerson("owner");
        var client = await SignIn(owner);
        var route = $"{Space(owner.SpaceId)}/approvals";

        await PutFor<SpaceApprovalsResponse>(client, route, new SetSpaceApprovalsRequest("purchases", false));
        await PutFor<SpaceApprovalsResponse>(client, route, new SetSpaceApprovalsRequest("purchases", false));
        await PutFor<SpaceApprovalsResponse>(client, route, new SetSpaceApprovalsRequest("purchases", true));

        var rows = await InSpace(owner.SpaceId, owner.UserId, services =>
            services.GetRequiredService<AuditRepository>().ListEntriesAbout(owner.SpaceId, Token));
        var changes = rows.Where(row => row.Action == ApprovalLevelService.ChangedAction).ToList();

        changes.Should().HaveCount(2);
        changes.Should().OnlyContain(row => row.TargetKind == AuditTargets.Space && row.ActorId == owner.UserId);
        changes.Select(row => row.Data.GetRawText()).Should().ContainSingle(raw => raw.Contains("\"writes\"") && raw.Contains("\"purchases\""));
    }

    #endregion

    #region A Bot's Own Level

    [Fact]
    public async Task A_bot_follows_the_space_until_it_chooses_and_can_go_back_to_following_it()
    {
        var owner = await SeedPerson("owner");
        var client = await SignIn(owner);
        var bot = await CreateBot(client, owner.SpaceId);
        var route = $"{Space(owner.SpaceId)}/bots/{bot.Id}/definition";

        var first = await GetFor<BotDetail>(client, route);
        var chosen = await PutFor<BotDetail>(client, route, Nothing() with { ApprovalLevel = "purchases" });
        var kept = await PutFor<BotDetail>(client, route, Nothing() with { Name = "Renamed" });
        var following = await PutFor<BotDetail>(client, route, Nothing() with { ApprovalLevel = "space" });
        var unknown = await client.Put(route, Nothing() with { ApprovalLevel = "sometimes" });

        first.ApprovalLevel.Should().Be("space");
        chosen.ApprovalLevel.Should().Be("purchases");
        kept.ApprovalLevel.Should().Be("purchases", "an update that leaves the level out keeps it");
        following.ApprovalLevel.Should().Be("space");
        unknown.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await Title(unknown)).Should().Be(ApprovalLevelService.UnknownBotLevel);

        var rows = await InSpace(owner.SpaceId, owner.UserId, services =>
            services.GetRequiredService<AuditRepository>().ListEntriesAbout(bot.Id, Token));
        rows.Where(row => row.Action == "bot.updated").Select(row => row.Data.GetRawText())
            .Should().Contain(raw => raw.Contains("approval_level") && raw.Contains("\"purchases\"") && raw.Contains("\"space\""));
    }

    [Fact]
    public async Task A_locked_space_refuses_a_looser_bot_and_keeps_a_level_stored_before_the_lock()
    {
        var owner = await SeedPerson("owner");
        var client = await SignIn(owner);
        var bot = await CreateBot(client, owner.SpaceId);
        var route = $"{Space(owner.SpaceId)}/bots/{bot.Id}/definition";

        await PutFor<BotDetail>(client, route, Nothing() with { ApprovalLevel = "never" });
        await PutFor<SpaceApprovalsResponse>(client, $"{Space(owner.SpaceId)}/approvals", new SetSpaceApprovalsRequest("writes", true));
        var renamed = await PutFor<BotDetail>(client, route, Nothing() with { Name = "Renamed" });
        var stricter = await PutFor<BotDetail>(client, route, Nothing() with { ApprovalLevel = "writes" });
        var looser = await client.Put(route, Nothing() with { ApprovalLevel = "purchases" });

        renamed.ApprovalLevel.Should().Be("never", "an unrelated save is not refused; the gate holds the bot at the space level");
        stricter.ApprovalLevel.Should().Be("writes");
        looser.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await Title(looser)).Should().Be(ApprovalLevelService.LooserThanLockedSpace(ApprovalLevel.AskBeforeWrites));
    }

    #endregion

    #region Private Methods

    private static UpdateBotRequest Nothing() => new(null, null, null, null, null, null, null, null, null, null, null, null, null);

    private static string Space(Guid spaceId) => $"/api/spaces/{spaceId}";

    private Task<ApiClient> SignIn((string Email, string Password, Guid UserId, Guid SpaceId) person) =>
        SignIn(person.Email, person.Password);

    private async Task<ApiClient> SignIn(string email, string password)
    {
        var client = NewClient();
        (await client.SignIn(email, password)).EnsureSuccessStatusCode();
        return client;
    }

    private async Task<T> InSpace<T>(Guid spaceId, Guid userId, Func<IServiceProvider, Task<T>> work)
    {
        await using var scope = Services.CreateAsyncScope();
        scope.ServiceProvider.GetRequiredService<TenantContext>().Set(spaceId, userId);
        await using var tenant = await scope.ServiceProvider.GetRequiredService<TenantScope>().Begin(Token);
        var result = await work(scope.ServiceProvider);
        await tenant.Commit(Token);
        return result;
    }

    private static async Task<BotSummary> CreateBot(ApiClient client, Guid spaceId)
    {
        var connection = await PostFor<ModelConnectionSummary>(
            client,
            $"{Space(spaceId)}/model-connections",
            new CreateModelConnectionRequest(ScriptedModelProvider.ConnectionKind, "Scripted", null, null, "scripted"));
        return await PostFor<BotSummary>(client, $"{Space(spaceId)}/bots", new CreateBotRequest("Helper", "Answer briefly.", connection.Id, null));
    }

    private static async Task<string?> Title(HttpResponseMessage response) =>
        (await response.Content.ReadFromJsonAsync<JsonElement>(Token)).GetProperty("title").GetString();

    private static async Task<T> PostFor<T>(ApiClient client, string path, object body) =>
        await ReadAs<T>(await client.Post(path, body), HttpStatusCode.Created);

    private static async Task<T> PutFor<T>(ApiClient client, string path, object body) =>
        await ReadAs<T>(await client.Put(path, body), HttpStatusCode.OK);

    private static async Task<T> GetFor<T>(ApiClient client, string path) =>
        await ReadAs<T>(await client.Get(path), HttpStatusCode.OK);

    private static async Task<T> ReadAs<T>(HttpResponseMessage response, HttpStatusCode expected)
    {
        response.StatusCode.Should().Be(expected, await response.Content.ReadAsStringAsync(Token));
        return (await response.Content.ReadFromJsonAsync<T>(Token))!;
    }

    #endregion
}
