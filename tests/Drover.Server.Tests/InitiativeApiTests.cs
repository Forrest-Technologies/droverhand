namespace Drover.Server.Tests;

/// <summary>The initiative API is private to the signed-in person even when another person is an admin.</summary>
public sealed class InitiativeApiTests(PostgresServer postgres) : ServerTestBase(postgres)
{
    #region Private Fields

    private ScriptedModel script = new();

    #endregion

    #region Overrides

    protected override void ConfigureServices(IServiceCollection services) =>
        services.AddSingleton<IModelClientProvider>(_ => new ScriptedModelProvider(script));

    #endregion

    #region A Person's Initiative

    [Fact]
    public async Task Only_the_person_changes_their_initiative_settings()
    {
        var alice = await SeedPerson("alice");
        var admin = await SeedMember(alice.SpaceId, "admin", MembershipRole.Admin);
        var asAlice = await SignIn(alice.Email, alice.Password);
        var asAdmin = await SignIn(admin.Email, admin.Password);
        var bot = await CreateBot(asAlice, alice.SpaceId);
        var aliceApi = Api(asAlice);
        var adminApi = Api(asAdmin);

        var saved = await aliceApi.SetBotInitiative(
            alice.SpaceId,
            bot.Id,
            BuildInitiativeSettings("off"),
            Token);
        await adminApi.SetBotInitiative(
            alice.SpaceId,
            bot.Id,
            BuildInitiativeSettings("suggest", timeZone: "Europe/Berlin"),
            Token);
        var aliceAgain = await aliceApi.GetBotInitiative(alice.SpaceId, bot.Id, "UTC", Token);
        var adminAgain = await adminApi.GetBotInitiative(alice.SpaceId, bot.Id, "Europe/Berlin", Token);

        saved.Level.Should().Be("off");
        aliceAgain.Level.Should().Be("off");
        aliceAgain.QuietHours.TimeZone.Should().Be("UTC");
        adminAgain.Level.Should().Be("suggest");
        adminAgain.QuietHours.TimeZone.Should().Be("Europe/Berlin");
    }

    [Fact]
    public async Task A_person_pauses_for_today_until_midnight_where_they_are_and_nobody_else_is_paused()
    {
        var alice = await SeedPerson("alice");
        var admin = await SeedMember(alice.SpaceId, "admin", MembershipRole.Admin);
        var asAlice = await SignIn(alice.Email, alice.Password);
        var asAdmin = await SignIn(admin.Email, admin.Password);
        var bot = await CreateBot(asAlice, alice.SpaceId);
        var aliceApi = Api(asAlice);
        var adminApi = Api(asAdmin);

        var before = DateTimeOffset.UtcNow;
        var paused = await aliceApi.PauseBotInitiative(alice.SpaceId, bot.Id, new(true, "Pacific/Auckland"), Token);
        var adminView = await adminApi.GetBotInitiative(alice.SpaceId, bot.Id, "UTC", Token);
        var zone = TimeZoneInfo.FindSystemTimeZoneById("Pacific/Auckland");
        var resumed = await aliceApi.PauseBotInitiative(alice.SpaceId, bot.Id, new(false), Token);

        paused.PausedUntil.Should().BeAfter(before).And.BeBefore(before + TimeSpan.FromHours(25));
        TimeZoneInfo.ConvertTime(paused.PausedUntil!.Value, zone).TimeOfDay.Should().Be(TimeSpan.Zero);
        adminView.PausedUntil.Should().BeNull("a pause is one person's own");
        resumed.PausedUntil.Should().BeNull("the person can go on again whenever they like");
    }

    [Fact]
    public async Task A_person_adds_changes_and_removes_entries_but_another_admin_cannot_touch_them()
    {
        var alice = await SeedPerson("alice");
        var admin = await SeedMember(alice.SpaceId, "admin", MembershipRole.Admin);
        var asAlice = await SignIn(alice.Email, alice.Password);
        var asAdmin = await SignIn(admin.Email, admin.Password);
        var bot = await CreateBot(asAlice, alice.SpaceId);
        var aliceApi = Api(asAlice);

        var added = await aliceApi.AddPlanEntry(
            alice.SpaceId,
            bot.Id,
            new("goals", "Finish the release.", new DateTimeOffset(2026, 12, 5, 10, 0, 0, TimeSpan.Zero)),
            Token);
        var changed = await aliceApi.ChangePlanEntry(
            alice.SpaceId,
            bot.Id,
            added.Id,
            new("upcoming", "Ship the release."),
            Token);
        var blockedChange = await asAdmin.Put(
            $"{PlanPath(alice.SpaceId, bot.Id)}/{added.Id}",
            new ChangePlanEntryRequest("goals", "Delete their plan."));
        var blockedRemove = await asAdmin.Delete($"{PlanPath(alice.SpaceId, bot.Id)}/{added.Id}");

        changed.List.Should().Be("upcoming");
        changed.Text.Should().Be("Ship the release.");
        blockedChange.StatusCode.Should().Be(HttpStatusCode.NotFound);
        blockedRemove.StatusCode.Should().Be(HttpStatusCode.NotFound);
        (await aliceApi.GetBotPlan(alice.SpaceId, bot.Id, Token)).Should()
            .ContainSingle()
            .Which.Text.Should().Be("Ship the release.");

        await aliceApi.RemovePlanEntry(alice.SpaceId, bot.Id, added.Id, Token);
        (await aliceApi.GetBotPlan(alice.SpaceId, bot.Id, Token)).Should().BeEmpty();
    }

    [Fact]
    public async Task The_card_always_reports_todays_spend_and_an_unpriced_call()
    {
        var alice = await SeedPerson("alice");
        var asAlice = await SignIn(alice.Email, alice.Password);
        var bot = await CreateBot(asAlice, alice.SpaceId);
        await SeedUse(alice.SpaceId, alice.UserId, bot.Id, 90, 30, cost: null);

        var initiative = await Api(asAlice).GetBotInitiative(alice.SpaceId, bot.Id, "UTC", Token);

        initiative.Spend.InputTokens.Should().Be(90);
        initiative.Spend.OutputTokens.Should().Be(30);
        initiative.Spend.Cost.Should().BeNull();
        initiative.Spend.HasUnpricedCalls.Should().BeTrue();
    }

    [Fact]
    public async Task Initiative_settings_missing_field_returns_400()
    {
        var alice = await SeedPerson("alice");
        var asAlice = await SignIn(alice.Email, alice.Password);
        var bot = await CreateBot(asAlice, alice.SpaceId);
        var path = $"{Space(alice.SpaceId)}/bots/{bot.Id}/initiative";

        foreach (var missing in new[] { "quietHours", "sources", "dailyBudget", "kinds" })
        {
            var request = new Dictionary<string, object?>
            {
                ["level"] = "draft",
                ["sources"] = new[] { "conversations", "notes", "tool_reads" },
                ["quietHours"] = new QuietHoursBody("21:00", "07:00", "UTC"),
                ["briefTime"] = "08:00",
                ["dailyBudget"] = new DailyBudgetBody(),
                ["actAfterUntrusted"] = "ask",
                ["mutedTopics"] = Array.Empty<string>(),
                ["kinds"] = new InitiativeKindsBody(),
                ["dreamApply"] = "review",
            };
            request.Remove(missing);

            var response = await asAlice.Put(path, request);

            response.StatusCode.Should().Be(HttpStatusCode.BadRequest, $"{missing} is required");
        }
    }

    #endregion

    #region Test Setup

    private static UpdateInitiativeRequest BuildInitiativeSettings(string level, string timeZone = "UTC") =>
        new(
            level,
            ["conversations", "notes", "tool_reads"],
            new("21:00", "07:00", timeZone),
            "08:00",
            new(Tokens: 1000),
            "ask",
            [],
            new(),
            "review");

    private static string Space(Guid spaceId) => $"/api/spaces/{spaceId}";

    private static string PlanPath(Guid spaceId, Guid botId) => $"{Space(spaceId)}/bots/{botId}/plan";

    private DroverApi Api(ApiClient client) => new(NewRelay(client)) { AntiforgeryToken = client.Cookie("XSRF-TOKEN") };

    private async Task<ApiClient> SignIn(string email, string password)
    {
        var client = NewClient();
        (await client.SignIn(email, password)).EnsureSuccessStatusCode();
        return client;
    }

    private static async Task<BotSummary> CreateBot(ApiClient client, Guid spaceId)
    {
        var connection = await PostFor<ModelConnectionSummary>(
            client,
            $"{Space(spaceId)}/model-connections",
            new CreateModelConnectionRequest(ScriptedModelProvider.ConnectionKind, "Scripted", null, null, "scripted"),
            HttpStatusCode.Created);
        return await PostFor<BotSummary>(
            client,
            $"{Space(spaceId)}/bots",
            new CreateBotRequest("Helper", "Answer briefly.", connection.Id, null),
            HttpStatusCode.Created);
    }

    private async Task SeedUse(Guid spaceId, Guid userId, Guid botId, long input, long output, decimal? cost)
    {
        await using var scope = Services.CreateAsyncScope();
        var provider = scope.ServiceProvider;
        provider.GetRequiredService<TenantContext>().Set(spaceId, userId);
        await using var transaction = await provider.GetRequiredService<TenantScope>().Begin(Token);
        var db = provider.GetRequiredService<DroverDbContext>();
        var bot = await db.Bots.SingleAsync(found => found.Id == botId, Token);
        var thread = new ChatThread
        {
            BotId = botId,
            OwnerUserId = userId,
            AudienceUserId = userId,
            Title = "Budget proof",
        };
        var run = new Run
        {
            ThreadId = thread.Id,
            BotId = botId,
            PrincipalUserId = userId,
        };
        run.RootRunId = run.Id;
        db.Threads.Add(thread);
        db.Runs.Add(run);
        db.UsageRecords.Add(new UsageRecord
        {
            RunId = run.Id,
            RootRunId = run.Id,
            BotId = botId,
            Model = bot.Model,
            InputTokens = input,
            OutputTokens = output,
            Cost = cost,
            Currency = "USD",
            CreatedAt = DateTimeOffset.UtcNow,
        });
        await transaction.Commit(Token);
    }

    private static async Task<T> PostFor<T>(ApiClient client, string path, object body, HttpStatusCode expected)
    {
        var response = await client.Post(path, body);
        response.StatusCode.Should().Be(expected, await response.Content.ReadAsStringAsync(Token));
        return (await response.Content.ReadFromJsonAsync<T>(Token))!;
    }

    #endregion
}
