namespace Drover.Server.Tests;

/// <summary>
/// A space's bot defaults through the HTTP API over real PostgreSQL: a new bot starts from them, changing one changes no
/// bot already there, "Apply to all bots" lists what it will change and then changes exactly that, a default the space
/// does not let bots change cannot be loosened by a bot, only owners and admins change them, and every change is in the
/// audit log.
/// </summary>
public sealed class BotDefaultsApiTests(PostgresServer postgres) : ServerTestBase(postgres)
{
    #region Overrides

    protected override void ConfigureServices(IServiceCollection services) =>
        services.AddSingleton<IModelClientProvider>(_ => new ScriptedModelProvider(new ScriptedModel()));

    #endregion

    #region New Bots

    [Fact]
    public async Task A_new_bot_starts_with_the_space_default_model_memory_voice_sandbox_and_limits()
    {
        var owner = await SeedPerson("owner");
        var client = await SignIn(owner);
        var first = await AddConnection(client, owner.SpaceId, "First");
        var second = await AddConnection(client, owner.SpaceId, "Second");
        await SeedCatalogEntry(owner.SpaceId, owner.UserId, second, "reader", new ModelCapabilities { TextToSpeech = true });
        await SeedCatalogEntry(owner.SpaceId, owner.UserId, second, "caller", new ModelCapabilities { RealtimeVoice = true });
        var voice = new BotVoiceBody(new VoiceChoiceBody(second, "reader", "nova"), new VoiceChoiceBody(second, "caller"));
        var defaults = Plain() with
        {
            ModelConnectionId = second,
            Model = "space-model",
            MemoryEnabled = true,
            Voice = voice,
            SandboxPolicy = "subtree",
            SandboxNetwork = "open",
            MaxSteps = 12,
            MaxTokens = 40_000,
            MaxDelegations = 2,
        };
        await PutFor<SpaceBotDefaultsResponse>(client, Defaults(owner.SpaceId), defaults);

        var unnamed = await PostFor<BotSummary>(client, $"{Space(owner.SpaceId)}/bots", new CreateBotRequest("Unnamed", "Help.", Guid.Empty, null));
        var named = await PostFor<BotSummary>(client, $"{Space(owner.SpaceId)}/bots", new CreateBotRequest("Named", "Help.", first, "scripted"));
        var fromDefaults = await GetFor<BotDetail>(client, $"{Space(owner.SpaceId)}/bots/{unnamed.Id}/definition");
        var withOwnModel = await GetFor<BotDetail>(client, $"{Space(owner.SpaceId)}/bots/{named.Id}/definition");

        fromDefaults.Should().Match<BotDetail>(bot => bot.ModelConnectionId == second && bot.Model == "space-model"
            && bot.MemorySettings.Enabled
            && bot.SandboxPolicy == "subtree" && bot.SandboxSettings.Network == "open" && !bot.SandboxSettings.Desktop
            && bot.RunLimits.MaxSteps == 12 && bot.RunLimits.MaxTokens == 40_000 && bot.RunLimits.MaxDelegations == 2);
        fromDefaults.Voice.Should().BeEquivalentTo(voice);
        withOwnModel.Should().Match<BotDetail>(bot => bot.ModelConnectionId == first && bot.Model == "scripted"
            && bot.MemorySettings.Enabled && bot.SandboxPolicy == "subtree" && bot.RunLimits.MaxSteps == 12,
            "a model the maker names wins, and everything else still starts from the space");
    }

    [Fact]
    public async Task Changing_a_default_changes_no_bot_already_there()
    {
        var owner = await SeedPerson("owner");
        var client = await SignIn(owner);
        var bot = await CreateBot(client, owner.SpaceId, "Helper");

        await PutFor<SpaceBotDefaultsResponse>(client, Defaults(owner.SpaceId), Plain() with { MemoryEnabled = true, MaxSteps = 5 });
        var read = await GetFor<BotDetail>(client, $"{Space(owner.SpaceId)}/bots/{bot.Id}/definition");

        read.MemorySettings.Enabled.Should().BeFalse();
        read.RunLimits.MaxSteps.Should().BeNull();
    }

    [Fact]
    public async Task A_default_that_names_nothing_or_a_connection_of_another_space_is_refused_in_words()
    {
        var owner = await SeedPerson("owner");
        var stranger = await SeedPerson("stranger");
        var client = await SignIn(owner);
        var strangers = await AddConnection(await SignIn(stranger), stranger.SpaceId, "Theirs");

        var named = await client.Put(Defaults(owner.SpaceId), Plain() with { SandboxPolicy = "named" });
        var allowlist = await client.Put(Defaults(owner.SpaceId), Plain() with { SandboxPolicy = "private", SandboxNetwork = "allowlist" });
        var elsewhere = await client.Put(Defaults(owner.SpaceId), Plain() with { ModelConnectionId = strangers, Model = "scripted" });
        var unknown = await client.Put(Defaults(owner.SpaceId), Plain() with { SandboxPolicy = "everyone" });

        named.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        allowlist.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        elsewhere.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await Title(elsewhere)).Should().Be("Choose a model connection of this space.");
        unknown.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await GetFor<SpaceBotDefaultsResponse>(client, Defaults(owner.SpaceId))).Defaults.Should().Be(Plain() with { SandboxPolicy = "none" });
    }

    #endregion

    #region Apply To All Bots

    [Fact]
    public async Task Apply_to_all_bots_lists_what_will_change_and_changes_exactly_that()
    {
        var owner = await SeedPerson("owner");
        var client = await SignIn(owner);
        var alpha = await CreateBot(client, owner.SpaceId, "Alpha");
        var beta = await CreateBot(client, owner.SpaceId, "Beta");
        await PutFor<BotDetail>(client, $"{Space(owner.SpaceId)}/bots/{beta.Id}/definition", Nothing() with { MemorySettings = new MemorySettingsBody(true, "summarization", null, null), RunLimits = new RunLimitsBody(9, null, null) });
        await PutFor<SpaceBotDefaultsResponse>(client, Defaults(owner.SpaceId), Plain() with { MemoryEnabled = true, MaxSteps = 9 });

        var memory = await GetFor<BotDefaultsPreview>(client, $"{Defaults(owner.SpaceId)}/apply/memory");
        var applied = await PostOk<IReadOnlyList<BotDefaultsChange>>(client, $"{Defaults(owner.SpaceId)}/apply", new ApplyBotDefaultsRequest("memory", memory.Fingerprint));
        var alphaAfter = await GetFor<BotDetail>(client, $"{Space(owner.SpaceId)}/bots/{alpha.Id}/definition");
        var again = await GetFor<BotDefaultsPreview>(client, $"{Defaults(owner.SpaceId)}/apply/memory");

        memory.Changes.Should().Equal(new BotDefaultsChange(alpha.Id, "Alpha", "Remembers nothing", "Remembers people"));
        applied.Should().Equal(memory.Changes);
        alphaAfter.MemorySettings.Enabled.Should().BeTrue();
        alphaAfter.RunLimits.MaxSteps.Should().BeNull("applying the memory default changes nothing else");
        again.Changes.Should().BeEmpty();

        var rows = await InSpace(owner.SpaceId, owner.UserId, async services =>
        {
            var audit = services.GetRequiredService<AuditRepository>();
            return (await audit.ListEntriesAbout(owner.SpaceId, Token)).Concat(await audit.ListEntriesAbout(alpha.Id, Token)).ToList();
        });
        rows.Should().ContainSingle(row => row.Action == BotDefaultsService.AppliedAction && row.ActorId == owner.UserId)
            .Which.Data.GetRawText().Should().Contain(alpha.Id.ToString());
        rows.Where(row => row.Action == "bot.updated").Should().ContainSingle("the one bot changed records its change");
    }

    [Fact]
    public async Task A_list_that_no_longer_matches_the_bots_changes_nothing_and_returns_the_list_as_it_is_now()
    {
        var owner = await SeedPerson("owner");
        var client = await SignIn(owner);
        var alpha = await CreateBot(client, owner.SpaceId, "Alpha");
        await PutFor<SpaceBotDefaultsResponse>(client, Defaults(owner.SpaceId), Plain() with { MaxSteps = 4 });
        var seen = await GetFor<BotDefaultsPreview>(client, $"{Defaults(owner.SpaceId)}/apply/limits");
        var beta = await CreateBot(client, owner.SpaceId, "Beta");
        await PutFor<BotDetail>(client, $"{Space(owner.SpaceId)}/bots/{beta.Id}/definition", Nothing() with { RunLimits = new RunLimitsBody(30, null, null) });

        var stale = await client.Post($"{Defaults(owner.SpaceId)}/apply", new ApplyBotDefaultsRequest("limits", seen.Fingerprint));
        var now = (await stale.Content.ReadFromJsonAsync<BotDefaultsPreview>(Token))!;
        var alphaAfter = await GetFor<BotDetail>(client, $"{Space(owner.SpaceId)}/bots/{alpha.Id}/definition");

        seen.Changes.Select(change => change.BotId).Should().Equal(alpha.Id);
        stale.StatusCode.Should().Be(HttpStatusCode.Conflict);
        now.Changes.Select(change => change.BotName).Should().BeEquivalentTo(["Alpha", "Beta"]);
        now.Changes.Single(change => change.BotName == "Beta").Should().Match<BotDefaultsChange>(change => change.Now == "30 model calls" && change.After == "4 model calls");
        alphaAfter.RunLimits.MaxSteps.Should().BeNull("nothing changes when the list was not the one the person saw");
    }

    #endregion

    #region Narrowing

    [Fact]
    public async Task A_bot_may_tighten_a_default_and_may_loosen_it_only_where_the_space_lets_it()
    {
        var owner = await SeedPerson("owner");
        var client = await SignIn(owner);
        var bot = await CreateBot(client, owner.SpaceId, "Helper");
        var route = $"{Space(owner.SpaceId)}/bots/{bot.Id}/definition";
        await PutFor<SpaceBotDefaultsResponse>(client, Defaults(owner.SpaceId), Plain() with { SandboxPolicy = "private", MemoryChangeable = false, SandboxChangeable = false });

        var memoryOn = await client.Put(route, Nothing() with { MemorySettings = new MemorySettingsBody(true, "summarization", null, null) });
        var shared = await client.Put(route, Nothing() with { SandboxPolicy = "subtree" });
        var open = await client.Put(route, Nothing() with { SandboxPolicy = "private", SandboxSettings = new SandboxSettingsBody("open", [], null) });
        var screen = await client.Put(route, Nothing() with { SandboxPolicy = "private", SandboxSettings = new SandboxSettingsBody("off", [], null, Desktop: true) });
        var stricter = await PutFor<BotDetail>(client, route, Nothing() with { SandboxPolicy = "none" });
        var renamed = await PutFor<BotDetail>(client, route, Nothing() with { Name = "Renamed" });

        memoryOn.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await Title(memoryOn)).Should().Be(new BotDefaults { MemoryChangeable = false }.FindLooserMemory(true));
        shared.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        open.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        screen.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        stricter.SandboxPolicy.Should().Be("none");
        renamed.Name.Should().Be("Renamed");

        await PutFor<SpaceBotDefaultsResponse>(client, Defaults(owner.SpaceId), Plain() with { SandboxPolicy = "private" });
        var nowShared = await PutFor<BotDetail>(client, route, Nothing() with { SandboxPolicy = "subtree", MemorySettings = new MemorySettingsBody(true, "summarization", null, null) });
        nowShared.SandboxPolicy.Should().Be("subtree", "a changeable default may be loosened");
        nowShared.MemorySettings.Enabled.Should().BeTrue();
    }

    [Fact]
    public async Task A_limit_the_space_does_not_let_bots_change_is_a_ceiling_for_every_bot()
    {
        var owner = await SeedPerson("owner");
        var client = await SignIn(owner);
        var bot = await CreateBot(client, owner.SpaceId, "Helper");
        var route = $"{Space(owner.SpaceId)}/bots/{bot.Id}/definition";
        await PutFor<SpaceBotDefaultsResponse>(client, Defaults(owner.SpaceId), Plain() with { MaxSteps = 10, LimitsChangeable = false });

        var higher = await client.Put(route, Nothing() with { RunLimits = new RunLimitsBody(11, null, null) });
        var lower = await PutFor<BotDetail>(client, route, Nothing() with { RunLimits = new RunLimitsBody(3, null, null) });

        higher.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await Title(higher)).Should().Contain("from 1 to 10");
        lower.RunLimits.MaxSteps.Should().Be(3);
    }

    #endregion

    #region Roles And Audit

    [Fact]
    public async Task A_member_reads_the_defaults_and_cannot_change_or_apply_them_while_an_admin_can()
    {
        var owner = await SeedPerson("owner");
        var admin = await SeedMember(owner.SpaceId, "admin", MembershipRole.Admin);
        var member = await SeedMember(owner.SpaceId, "member", MembershipRole.Member);
        var asAdmin = await SignIn(admin.Email, admin.Password);
        var asMember = await SignIn(member.Email, member.Password);
        var route = Defaults(owner.SpaceId);

        var first = await GetFor<SpaceBotDefaultsResponse>(asMember, route);
        var denied = await asMember.Put(route, Plain() with { MemoryEnabled = true });
        var listDenied = await asMember.Get($"{route}/apply/memory");
        var applyDenied = await asMember.Post($"{route}/apply", new ApplyBotDefaultsRequest("memory", "x"));
        var saved = await PutFor<SpaceBotDefaultsResponse>(asAdmin, route, Plain() with { MemoryEnabled = true });
        var unknown = await asAdmin.Get($"{route}/apply/everything");

        first.Defaults.Should().Be(Plain() with { SandboxPolicy = "none" });
        denied.StatusCode.Should().Be(HttpStatusCode.Forbidden);
        listDenied.StatusCode.Should().Be(HttpStatusCode.Forbidden);
        applyDenied.StatusCode.Should().Be(HttpStatusCode.Forbidden);
        saved.Defaults.MemoryEnabled.Should().BeTrue();
        unknown.StatusCode.Should().Be(HttpStatusCode.NotFound);
    }

    [Fact]
    public async Task Every_change_to_a_default_is_in_the_audit_log_and_a_save_that_changes_nothing_is_not()
    {
        var owner = await SeedPerson("owner");
        var client = await SignIn(owner);
        var route = Defaults(owner.SpaceId);

        await PutFor<SpaceBotDefaultsResponse>(client, route, Plain() with { MemoryEnabled = true });
        await PutFor<SpaceBotDefaultsResponse>(client, route, Plain() with { MemoryEnabled = true });
        await PutFor<SpaceBotDefaultsResponse>(client, route, Plain() with { MemoryEnabled = true, MaxTokens = 20_000 });

        var rows = await InSpace(owner.SpaceId, owner.UserId, services =>
            services.GetRequiredService<AuditRepository>().ListEntriesAbout(owner.SpaceId, Token));
        var changes = rows.Where(row => row.Action == BotDefaultsService.ChangedAction).ToList();

        changes.Should().HaveCount(2);
        changes.Should().OnlyContain(row => row.TargetKind == AuditTargets.Space && row.ActorId == owner.UserId);
        changes.Select(row => row.Data.GetRawText()).Should().Contain(raw => raw.Contains("memory_enabled")).And.Contain(raw => raw.Contains("max_tokens") && raw.Contains("20000"));
    }

    #endregion

    #region Private Methods

    private static BotDefaultsBody Plain() => new(null, null, false, true, null, "none", "off", false, true, null, null, null, true);

    private static UpdateBotRequest Nothing() => new(null, null, null, null, null, null, null, null, null, null, null, null, null);

    private static string Space(Guid spaceId) => $"/api/spaces/{spaceId}";

    private static string Defaults(Guid spaceId) => $"{Space(spaceId)}/bot-defaults";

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

    private Task<bool> SeedCatalogEntry(Guid spaceId, Guid userId, Guid connectionId, string modelId, ModelCapabilities capabilities) =>
        InSpace(spaceId, userId, async services =>
        {
            var db = services.GetRequiredService<DroverDbContext>();
            db.ModelCatalog.Add(new ModelCatalogEntry { ModelConnectionId = connectionId, Model = modelId, DisplayName = "Plain", Capabilities = capabilities, LastSeenAt = Time.GetUtcNow() });
            await db.SaveChangesAsync(Token);
            return true;
        });

    private static async Task<Guid> AddConnection(ApiClient client, Guid spaceId, string name) =>
        (await PostFor<ModelConnectionSummary>(
            client,
            $"{Space(spaceId)}/model-connections",
            new CreateModelConnectionRequest(ScriptedModelProvider.ConnectionKind, name, null, null, "scripted"))).Id;

    private static async Task<BotSummary> CreateBot(ApiClient client, Guid spaceId, string name)
    {
        var connections = await GetFor<List<ModelConnectionSummary>>(client, $"{Space(spaceId)}/model-connections");
        var connection = connections.FirstOrDefault()?.Id ?? await AddConnection(client, spaceId, "Scripted");
        return await PostFor<BotSummary>(client, $"{Space(spaceId)}/bots", new CreateBotRequest(name, "Answer briefly.", connection, null));
    }

    private static async Task<string?> Title(HttpResponseMessage response) =>
        (await response.Content.ReadFromJsonAsync<JsonElement>(Token)).GetProperty("title").GetString();

    private static async Task<T> PostFor<T>(ApiClient client, string path, object body) =>
        await ReadAs<T>(await client.Post(path, body), HttpStatusCode.Created);

    private static async Task<T> PostOk<T>(ApiClient client, string path, object body) =>
        await ReadAs<T>(await client.Post(path, body), HttpStatusCode.OK);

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
