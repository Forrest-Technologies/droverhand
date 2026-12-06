namespace Drover.Server.Tests;

/// <summary>
/// A routine started by a call from another system, over the in-process server and real PostgreSQL: the address and
/// secret are made by owners and admins and shown once, a call with the right secret starts one ordinary run as the
/// routine's owner with the body attached, and every refusal is the same empty 404.
/// </summary>
public sealed class RoutineCallApiTests(PostgresServer postgres) : ServerTestBase(postgres)
{
    #region Private Fields

    private const string Prompt = "Look at what the build server sent and tell me what broke.";

    private const string Body = """{"build":"1482","status":"failed"}""";

    private const int MaxBodyBytes = 64;

    private const int MaxCallsPerHour = 2;

    private static readonly TimeSpan patience = TimeSpan.FromSeconds(30);

    private ScriptedModel script = new([new TextOutput("Build 1482 failed in the tests.")]);

    private ScriptedModelProvider? model;

    #endregion

    #region Overrides

    protected override IReadOnlyDictionary<string, string?> Settings => new Dictionary<string, string?>
    {
        ["Drover:SignInRateLimit:PermitLimit"] = "1000",
        [$"Drover:Policy:Rules:{nameof(DeploymentPolicy.MaxCallBodyBytes)}"] = MaxBodyBytes.ToString(CultureInfo.InvariantCulture),
        [$"Drover:Policy:Rules:{nameof(DeploymentPolicy.MaxCallsPerRoutinePerHour)}"] = MaxCallsPerHour.ToString(CultureInfo.InvariantCulture),
    };

    protected override void ConfigureServices(IServiceCollection services) =>
        services.AddSingleton<IModelClientProvider>(_ => model ??= new ScriptedModelProvider(script));

    #endregion

    #region Calls

    [Fact]
    public async Task A_valid_call_starts_one_run_as_the_routines_owner()
    {
        var (owner, ownerId, spaceId, botId) = await SignedInOwner();
        var routine = await MakeCallRoutine(owner, spaceId, botId);

        var response = await Call(routine.CallPath!, routine.CallSecret, Body);

        response.StatusCode.Should().Be(HttpStatusCode.Accepted);
        (await response.Content.ReadAsStringAsync(Token)).Should().BeEmpty("the caller is never given the bot's reply");
        var run = await WaitForCompleted(owner, spaceId, (await LastOf(owner, Schedules(spaceId, botId))).LastRunId!.Value);
        var after = await LastOf(owner, Schedules(spaceId, botId));
        var messages = await GetFor<List<MessageResponse>>(owner, $"{Space(spaceId)}/threads/{run.ThreadId}/messages");
        var stored = await InSpace(spaceId, ownerId, db => db.Runs.AsNoTracking().ToListAsync(Token));

        stored.Should().ContainSingle("one call starts exactly one run").Which.Should().Match<Run>(only =>
            only.Id == run.Id && only.PrincipalUserId == ownerId && only.Trigger == RunTrigger.Schedule);
        messages[0].ScheduleId.Should().Be(routine.Id);
        messages[0].AuthorUserId.Should().Be(ownerId);
        messages[0].Parts.Select(part => part.Kind).Should().Equal("text", "call_body");
        messages[0].Parts[0].Text.Should().Be(Prompt);
        messages[0].Parts[1].Text.Should().Be(Body, "the body is attached as it came, as text");
        after.Should().Match<BotScheduleResponse>(schedule =>
            schedule.LastOutcome == "completed" && schedule.CallsToday == 1 && schedule.CallsRefusedToday == 0
            && schedule.CallsDay == DateOnly.FromDateTime(Time.GetUtcNow().UtcDateTime));
    }

    [Fact]
    public async Task Every_refusal_is_the_same_404_with_no_body()
    {
        var (owner, ownerId, spaceId, botId) = await SignedInOwner();
        var schedules = Schedules(spaceId, botId);
        var routine = await MakeCallRoutine(owner, spaceId, botId);
        var off = await MakeCallRoutine(owner, spaceId, botId);
        (await owner.Put($"{schedules}/{off.Id}", new BotScheduleBody(null, null, Prompt, "same_thread", false, "call"))).EnsureSuccessStatusCode();
        var timed = await PostFor<BotScheduleResponse>(owner, schedules, new BotScheduleBody("0 9 * * *", "UTC", Prompt, "same_thread", true), HttpStatusCode.Created);
        var otherBot = await CreateBot(owner, spaceId, "Watcher");
        var paused = await MakeCallRoutine(owner, spaceId, otherBot);
        (await owner.Post($"{Space(spaceId)}/bots/{otherBot}/pause", null)).EnsureSuccessStatusCode();
        var unknownPath = $"/api/calls/{Base64Url.EncodeToString(RandomNumberGenerator.GetBytes(24))}";

        var refusals = new (string Case, HttpResponseMessage Response)[]
        {
            ("no secret", await Call(routine.CallPath!, secret: null, Body)),
            ("a wrong secret", await Call(routine.CallPath!, Base64Url.EncodeToString(RandomNumberGenerator.GetBytes(32)), Body)),
            ("another routine's secret", await Call(routine.CallPath!, paused.CallSecret, Body)),
            ("an unknown address", await Call(unknownPath, routine.CallSecret, Body)),
            ("an address far too long", await Call($"/api/calls/{new string('a', 300)}", routine.CallSecret, Body)),
            ("a routine that is off", await Call(off.CallPath!, off.CallSecret, Body)),
            ("a time routine's id", await Call($"/api/calls/{timed.Id}", routine.CallSecret, Body)),
            ("a paused bot", await Call(paused.CallPath!, paused.CallSecret, Body)),
            ("a body past the limit", await Call(routine.CallPath!, routine.CallSecret, new string('x', MaxBodyBytes + 1))),
        };

        foreach (var (name, response) in refusals)
        {
            response.StatusCode.Should().Be(HttpStatusCode.NotFound, name);
            (await response.Content.ReadAsByteArrayAsync(Token)).Should().BeEmpty(name);
            response.Content.Headers.ContentType.Should().BeNull(name);
            response.Content.Headers.ContentLength.Should().Be(0, name);
            (await Shape(response)).Should().Equal(await Shape(refusals[0].Response), $"{name} must look exactly like every other refusal");
        }

        (await InSpace(spaceId, ownerId, db => db.Runs.CountAsync(Token))).Should().Be(0, "no refusal starts a run");
        var stored = await InSpace(spaceId, ownerId, db => db.BotSchedules.AsNoTracking().ToDictionaryAsync(schedule => schedule.Id, Token));
        stored[routine.Id].Should().Match<BotSchedule>(counted => counted.CallsToday == 4 && counted.CallsRefusedToday == 4 && counted.LastOutcome == null);
        stored[paused.Id].Should().Match<BotSchedule>(counted => counted.CallsToday == 1 && counted.CallsRefusedToday == 1);
        stored[off.Id].CallsToday.Should().Be(0, "a routine that is off is not found, so nothing is counted on it");
    }

    [Fact]
    public async Task A_replaced_secret_ends_the_old_one_at_once()
    {
        var (owner, _, spaceId, botId) = await SignedInOwner();
        var schedules = Schedules(spaceId, botId);
        var routine = await MakeCallRoutine(owner, spaceId, botId);
        var (adminEmail, adminPassword, _) = await SeedMember(spaceId, "bob", MembershipRole.Admin);
        var admin = NewClient();
        (await admin.SignIn(adminEmail, adminPassword)).EnsureSuccessStatusCode();
        var (memberEmail, memberPassword, _) = await SeedMember(spaceId, "carol", MembershipRole.Member);
        var member = NewClient();
        (await member.SignIn(memberEmail, memberPassword)).EnsureSuccessStatusCode();

        var byMember = await member.Post($"{schedules}/{routine.Id}/call-secret", null);
        var memberList = await member.Get(schedules);
        var memberCreate = await member.Post(schedules, new BotScheduleBody(null, null, Prompt, "same_thread", true, "call"));
        var replacing = await admin.Post($"{schedules}/{routine.Id}/call-secret", null);
        var replaced = (await replacing.Content.ReadFromJsonAsync<BotScheduleResponse>(Token))!;
        var withOld = await Call(routine.CallPath!, routine.CallSecret, Body);
        var withNew = await Call(replaced.CallPath!, replaced.CallSecret, Body);

        byMember.StatusCode.Should().Be(HttpStatusCode.Forbidden, "only owners and admins replace a secret");
        memberList.StatusCode.Should().Be(HttpStatusCode.Forbidden, "only owners and admins see a routine's address");
        memberCreate.StatusCode.Should().Be(HttpStatusCode.Forbidden, "only owners and admins make a call routine");
        replacing.StatusCode.Should().Be(HttpStatusCode.OK);
        replacing.Headers.CacheControl!.NoStore.Should().BeTrue();
        replaced.CallPath.Should().Be(routine.CallPath, "the address stays; only the secret changes");
        replaced.CallSecret.Should().NotBeNullOrEmpty().And.NotBe(routine.CallSecret);
        withOld.StatusCode.Should().Be(HttpStatusCode.NotFound);
        withNew.StatusCode.Should().Be(HttpStatusCode.Accepted);
    }

    [Fact]
    public async Task A_body_past_the_limit_and_a_call_past_the_rate_are_refused()
    {
        script = new ScriptedModel([new TextOutput("First.")], [new TextOutput("Second.")], [new TextOutput("Third.")]);
        var (owner, ownerId, spaceId, botId) = await SignedInOwner();
        var routine = await MakeCallRoutine(owner, spaceId, botId);
        var atTheLimit = new string('x', MaxBodyBytes);

        var tooLarge = await Call(routine.CallPath!, routine.CallSecret, $"{atTheLimit}x");
        var first = await Call(routine.CallPath!, routine.CallSecret, atTheLimit);
        await WaitForCompleted(owner, spaceId, (await LastOf(owner, Schedules(spaceId, botId))).LastRunId!.Value);
        var second = await Call(routine.CallPath!, routine.CallSecret, Body);
        await WaitForCompleted(owner, spaceId, (await LastOf(owner, Schedules(spaceId, botId))).LastRunId!.Value);
        var overRate = await Call(routine.CallPath!, routine.CallSecret, Body);
        var refused = await LastOf(owner, Schedules(spaceId, botId));
        Time.Advance(TimeSpan.FromHours(1));
        var nextHour = await Call(routine.CallPath!, routine.CallSecret, Body);

        tooLarge.StatusCode.Should().Be(HttpStatusCode.NotFound, "a body one byte past the limit is refused");
        first.StatusCode.Should().Be(HttpStatusCode.Accepted, "a body exactly at the limit is taken");
        second.StatusCode.Should().Be(HttpStatusCode.Accepted);
        overRate.StatusCode.Should().Be(HttpStatusCode.NotFound, $"at most {MaxCallsPerHour} calls start a routine in an hour");
        (await overRate.Content.ReadAsByteArrayAsync(Token)).Should().BeEmpty();
        refused.Should().Match<BotScheduleResponse>(schedule =>
            schedule.LastOutcome == "calls_over_rate" && schedule.LastRunId == null && schedule.CallsToday == 4 && schedule.CallsRefusedToday == 2);
        nextHour.StatusCode.Should().Be(HttpStatusCode.Accepted, "the rate counts one hour");
        (await InSpace(spaceId, ownerId, db => db.Runs.CountAsync(Token))).Should().Be(3);
    }

    [Fact]
    public async Task The_secret_is_never_returned_logged_or_written_to_an_event()
    {
        var (owner, ownerId, spaceId, botId) = await SignedInOwner();
        var schedules = Schedules(spaceId, botId);
        var creating = await owner.Post(schedules, new BotScheduleBody(null, null, Prompt, "same_thread", true, "call"));
        var routine = (await creating.Content.ReadFromJsonAsync<BotScheduleResponse>(Token))!;
        var secret = routine.CallSecret!;

        (await Call(routine.CallPath!, secret, Body)).StatusCode.Should().Be(HttpStatusCode.Accepted);
        await WaitForCompleted(owner, spaceId, (await LastOf(owner, schedules)).LastRunId!.Value);
        var listed = await (await owner.Get(schedules)).Content.ReadAsStringAsync(Token);
        var updated = await (await owner.Put($"{schedules}/{routine.Id}", new BotScheduleBody(null, null, "Something new.", "same_thread", true, "call"))).Content.ReadAsStringAsync(Token);
        var events = await InSpace(spaceId, ownerId, db => db.RunEvents.AsNoTracking().Select(stored => stored.Data).ToListAsync(Token));
        var messages = await InSpace(spaceId, ownerId, db => db.Messages.AsNoTracking().Select(stored => stored.Parts).ToListAsync(Token));
        var audit = await InSpace(spaceId, ownerId, db => db.AuditLog.AsNoTracking().ToListAsync(Token));
        var stored = await InSpace(spaceId, ownerId, db => db.BotSchedules.AsNoTracking().SingleAsync(found => found.Id == routine.Id, Token));

        creating.StatusCode.Should().Be(HttpStatusCode.Created);
        creating.Headers.CacheControl!.NoStore.Should().BeTrue("an answer that holds a secret is not kept");
        secret.Length.Should().BeGreaterThanOrEqualTo(43, "the secret holds 256 random bits");
        routine.CallPath.Should().StartWith("/api/calls/");
        listed.Should().NotContain(secret).And.Contain(routine.CallPath!);
        updated.Should().NotContain(secret).And.NotContain("callSecret\":\"", "an edit that keeps the routine a call routine makes no new secret");
        events.Should().NotBeEmpty().And.OnlyContain(data => !data.GetRawText().Contains(secret, StringComparison.Ordinal));
        messages.Should().OnlyContain(parts => !JsonSerializer.Serialize(parts, JsonSerializerOptions.Default).Contains(secret, StringComparison.Ordinal));
        audit.Should().OnlyContain(entry => !JsonSerializer.Serialize(entry, JsonSerializerOptions.Default).Contains(secret, StringComparison.Ordinal));
        Logs.Entries.Should().OnlyContain(entry => !entry.Text.Contains(secret, StringComparison.Ordinal));
        stored.CallSecretHash.Should().Equal(SHA256.HashData(Encoding.UTF8.GetBytes(secret)), "only a fingerprint of the secret is kept");
    }

    [Fact]
    public async Task The_options_give_the_call_limits_for_the_space()
    {
        var (owner, _, spaceId, botId) = await SignedInOwner();
        var options = await GetFor<RoutineOptionsResponse>(owner, $"{Schedules(spaceId, botId)}/options");

        options.Should().Be(new RoutineOptionsResponse(true, MaxBodyBytes, MaxCallsPerHour));
    }

    #endregion

    #region Private Methods

    private static string Space(Guid spaceId) => $"/api/spaces/{spaceId}";

    private static string Schedules(Guid spaceId, Guid botId) => $"{Space(spaceId)}/bots/{botId}/schedules";

    private async Task<(ApiClient Client, Guid UserId, Guid SpaceId, Guid BotId)> SignedInOwner()
    {
        var (email, password, userId, spaceId) = await SeedPerson("alice");
        var client = NewClient();
        (await client.SignIn(email, password)).EnsureSuccessStatusCode();
        return (client, userId, spaceId, await CreateBot(client, spaceId, "Builder"));
    }

    private static async Task<BotScheduleResponse> MakeCallRoutine(ApiClient client, Guid spaceId, Guid botId)
    {
        var made = await PostFor<BotScheduleResponse>(
            client, Schedules(spaceId, botId), new BotScheduleBody(null, null, Prompt, "same_thread", true, "call"), HttpStatusCode.Created);
        made.Trigger.Should().Be("call");
        made.NextRunAt.Should().BeNull("a call routine is never due");
        made.CallSecret.Should().NotBeNullOrEmpty("the secret is given once, when it is made");
        return made;
    }

    private async Task<HttpResponseMessage> Call(string path, string? secret, string body)
    {
        using var http = NewOutsideClient();
        using var request = new HttpRequestMessage(HttpMethod.Post, path) { Content = new StringContent(body, Encoding.UTF8, "application/json") };

        if (secret is not null)
        {
            request.Headers.Add("X-Drover-Secret", secret);
        }

        var response = await http.SendAsync(request, Token);
        await response.Content.LoadIntoBufferAsync(Token);
        return response;
    }

    /// <summary>Everything a caller can read from a response but its date: status, every header, and the body.</summary>
    private static async Task<List<string>> Shape(HttpResponseMessage response) =>
    [
        $"{(int)response.StatusCode}",
        .. response.Headers.Where(header => header.Key != "Date").Select(header => $"{header.Key}: {string.Join(",", header.Value)}").Order(StringComparer.Ordinal),
        .. response.Content.Headers.Select(header => $"{header.Key}: {string.Join(",", header.Value)}").Order(StringComparer.Ordinal),
        Convert.ToHexString(await response.Content.ReadAsByteArrayAsync(Token)),
    ];

    private static async Task<Guid> CreateBot(ApiClient client, Guid spaceId, string name)
    {
        var connection = await PostFor<ModelConnectionSummary>(
            client,
            $"{Space(spaceId)}/model-connections",
            new CreateModelConnectionRequest(ScriptedModelProvider.ConnectionKind, $"Scripted for {name}", null, null, "scripted"),
            HttpStatusCode.Created);
        var bot = await PostFor<BotSummary>(client, $"{Space(spaceId)}/bots", new CreateBotRequest(name, "Read what comes in.", connection.Id, null), HttpStatusCode.Created);
        return bot.Id;
    }

    private static async Task<BotScheduleResponse> LastOf(ApiClient client, string schedules) =>
        (await GetFor<List<BotScheduleResponse>>(client, schedules)).Single();

    private static async Task<RunSummary> WaitForCompleted(ApiClient client, Guid spaceId, Guid runId)
    {
        var watch = Stopwatch.StartNew();

        while (true)
        {
            var run = await GetFor<RunSummary>(client, $"{Space(spaceId)}/runs/{runId}");

            if (run.Status is "completed")
            {
                return run;
            }

            (watch.Elapsed < patience).Should().BeTrue($"the run should complete; it is {run.Status}");
            await Task.Delay(50, Token);
        }
    }

    private async Task<T> InSpace<T>(Guid spaceId, Guid userId, Func<DroverDbContext, Task<T>> work)
    {
        await using var scope = Services.CreateAsyncScope();
        scope.ServiceProvider.GetRequiredService<TenantContext>().Set(spaceId, userId);
        await using var transaction = await scope.ServiceProvider.GetRequiredService<TenantScope>().Begin(Token);
        var result = await work(scope.ServiceProvider.GetRequiredService<DroverDbContext>());
        await transaction.Commit(Token);
        return result;
    }

    private static async Task<T> PostFor<T>(ApiClient client, string path, object? body, HttpStatusCode expected)
    {
        var response = await client.Post(path, body);
        response.StatusCode.Should().Be(expected, await response.Content.ReadAsStringAsync(Token));
        return (await response.Content.ReadFromJsonAsync<T>(Token))!;
    }

    private static async Task<T> GetFor<T>(ApiClient client, string path)
    {
        var response = await client.Get(path);
        response.StatusCode.Should().Be(HttpStatusCode.OK, await response.Content.ReadAsStringAsync(Token));
        return (await response.Content.ReadFromJsonAsync<T>(Token))!;
    }

    #endregion
}
