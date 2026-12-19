namespace Drover.Server.Tests;

/// <summary>
/// Verifies the server's live OpenAPI 3.2.0 export, non-development schema suppression, and Server-Sent Events wire
/// behavior against the checked-in contract (<c>contracts/openapi/v1.json</c>) and shared SSE protocol fixtures
/// (<c>contracts/openapi/sse/fixtures.json</c>).
/// </summary>
public sealed class OpenApiAndSseContractTests(PostgresServer postgres) : ServerTestBase(postgres)
{
    #region Private Fields

    private static readonly TimeSpan patience = TimeSpan.FromSeconds(30);

    private static readonly JsonSerializerOptions json = new(JsonSerializerDefaults.Web);

    private readonly TaskCompletionSource gate = new(TaskCreationOptions.RunContinuationsAsynchronously);

    private ScriptedModel script = new();

    private ScriptedModelProvider? model;

    #endregion

    #region Overrides

    protected override IReadOnlyDictionary<string, string?> Settings => new Dictionary<string, string?>
    {
        ["Drover:SignInRateLimit:PermitLimit"] = "1000",
        ["Runs:HeartbeatSeconds"] = "0.15",
    };

    protected override void ConfigureServices(IServiceCollection services)
    {
        services.AddSingleton<IModelClientProvider>(_ => model ??= new ScriptedModelProvider(script));
        // The in-process host drops an empty Last-Event-ID. Kestrel keeps it, and ReadCursor then rejects it.
        services.AddSingleton<IStartupFilter, PresentEmptyLastEventId>();
        services.AddSingleton(new BuiltinTool(
            "test.gate",
            "Gate",
            "Waits until the test opens it.",
            JsonElement.Parse("""{"type":"object","properties":{}}"""),
            ToolSensitivity.Read,
            async (_, cancellationToken) =>
            {
                await gate.Task.WaitAsync(cancellationToken);
                return JsonElement.Parse("""{"open":true}""");
            }));
    }

    #endregion

    #region OpenAPI Contract

    [Fact]
    public async Task Development_export_matches_v1_json_and_non_development_environments_refuse_it()
    {
        var exportResponse = await NewClient().Get("/openapi/v1.json");
        exportResponse.StatusCode.Should().Be(HttpStatusCode.OK);
        var exportedText = await exportResponse.Content.ReadAsStringAsync(Token);
        var exported = NormalizeOpenApi(JsonNode.Parse(exportedText)!);
        var baseline = NormalizeOpenApi(JsonNode.Parse(await File.ReadAllTextAsync(ContractPath("v1.json"), Token))!);

        exported["openapi"]!.GetValue<string>().Should().Be("3.2.0");
        exported["info"]!["version"]!.GetValue<string>().Should().Be("1.0.0");
        JsonNode.DeepEquals(baseline, exported).Should().BeTrue(
            "a fresh Development OpenAPI export must match contracts/openapi/v1.json");

        string[] lockedEnvironments = ["Production", "Staging"];
        foreach (var environment in lockedEnvironments)
        {
            var settings = new Dictionary<string, string?>(Settings)
            {
                ["environment"] = environment,
            };
            await using var peer = NewPeerServer(settings);
            var peerResponse = await NewClient(peer).Get("/openapi/v1.json");

            peerResponse.StatusCode.Should().Be(
                HttpStatusCode.NotFound,
                $"schema serving must remain disabled in {environment}");
            var peerBody = await peerResponse.Content.ReadAsStringAsync(Token);
            peerBody.Should().NotContain("/api/sign-in").And.NotContain("\"openapi\"");
        }
    }

    #endregion

    #region SSE Replay And Cursors

    [Fact]
    public async Task Wire_framing_heartbeats_delegation_and_cursor_precedence_match_the_shared_SSE_fixture()
    {
        using var fixtures = await LoadSseFixtures();
        var protocol = fixtures.RootElement.GetProperty("protocol");
        var cursorScenario = fixtures.RootElement.GetProperty("cursorResumeAndDelegation");

        var person = await SeedPerson("owner");
        var owner = NewClient();
        (await owner.SignIn(person.Email, person.Password)).EnsureSuccessStatusCode();
        var space = $"/api/spaces/{person.SpaceId}";
        var connection = await PostFor<ModelConnectionSummary>(
            owner,
            $"{space}/model-connections",
            new CreateModelConnectionRequest(ScriptedModelProvider.ConnectionKind, "Scripted", null, null, "scripted"));
        var lead = await PostFor<BotSummary>(
            owner,
            $"{space}/bots",
            new CreateBotRequest("Lead", "Delegate then summarize.", connection.Id, null));
        var helper = await PostFor<BotSummary>(
            owner,
            $"{space}/bots",
            new CreateBotRequest("Helper", "Answer briefly.", connection.Id, null, lead.Id));
        await Grant(person, lead.Id, DelegateTool.Name);
        await Grant(person, lead.Id, "test.gate");

        var thread = await PostFor<ThreadSummary>(
            owner,
            $"{space}/bots/{lead.Id}/threads",
            new CreateThreadRequest(null));
        var delegateArgs = JsonSerializer.Serialize(new { bot_id = helper.Id, task = "Check child." });
        script.Then(
            [new ToolCallOutput("g1", "test_gate")],
            [new ToolCallOutput("d1", DelegateTool.Name, delegateArgs)],
            [new TextOutput("Child reply.")],
            [new TextOutput("Root summary.")]);

        var sent = await PostFor<SendMessageResponse>(
            owner,
            $"{space}/threads/{thread.Id}/messages",
            new SendMessageRequest("Run delegation"));
        var rootRunId = sent.Run.Id;
        var eventsPath = $"{space}/runs/{rootRunId}/events";

        var rawLive = new StringBuilder();
        using (var live = await SendRawStream(owner.CookieHeader, null, eventsPath, null))
        {
            live.StatusCode.Should().Be(HttpStatusCode.OK);
            AssertSseHeaders(live, protocol.GetProperty("responseHeaders"));
            await using var body = await live.Content.ReadAsStreamAsync(Token);
            using var reader = new StreamReader(body, Encoding.UTF8);

            while (!rawLive.ToString().Contains(RunEventTypes.ToolStarted, StringComparison.Ordinal)
                || CountOccurrences(rawLive.ToString(), ": keep-alive") < 2)
            {
                var line = await reader.ReadLineAsync(Token).AsTask().WaitAsync(patience, Token);
                line.Should().NotBeNull();
                rawLive.Append(line).Append('\n');
            }
        }

        gate.SetResult();
        var finishedRun = await WaitForRun(owner, person.SpaceId, rootRunId, "completed");

        var fullRaw = await ReadRawStream(owner.CookieHeader, eventsPath, null);
        var allEvents = ParseWireEvents(fullRaw);
        allEvents.Select(item => item.Seq).Should().Equal(
            Enumerable.Range(1, (int)finishedRun.LastEventSeq).Select(index => (long)index));
        allEvents.Count(item => item.Type == RunEventTypes.RunCompleted).Should().Be(
            2,
            "the child run's completion travels inside the root stream before the root run's own completion");
        allEvents[^1].RunId.Should().Be(rootRunId);
        allEvents[^1].Type.Should().Be(RunEventTypes.RunCompleted);

        var maxSeq = (int)finishedRun.LastEventSeq;
        foreach (var testCase in cursorScenario.GetProperty("cursorPrecedenceCases").EnumerateArray())
        {
            var rawQuery = testCase.GetProperty("queryAfter").ValueKind == JsonValueKind.Null
                ? null
                : ClampFixtureCursor(testCase.GetProperty("queryAfter").GetString()!, maxSeq - 2);
            var rawHeader = testCase.GetProperty("lastEventId").ValueKind == JsonValueKind.Null
                ? null
                : ClampFixtureCursor(testCase.GetProperty("lastEventId").GetString()!, maxSeq - 3);
            var url = rawQuery is null ? eventsPath : $"{eventsPath}?after={Uri.EscapeDataString(rawQuery)}";
            var label = $"after={rawQuery ?? "<none>"} Last-Event-ID={(rawHeader is null ? "<none>" : rawHeader == "" ? "<empty>" : rawHeader)}";
            var presentEmptyLastEventId = rawHeader == "";

            using var response = await SendRawStream(
                owner.CookieHeader,
                null,
                url,
                presentEmptyLastEventId ? null : rawHeader,
                presentEmptyLastEventId);
            if (testCase.GetProperty("effectiveAfter").ValueKind == JsonValueKind.Null)
            {
                response.StatusCode.Should().Be(HttpStatusCode.BadRequest, label);
                response.Content.Headers.ContentType!.MediaType.Should().Be("application/problem+json", label);
                var problem = await response.Content.ReadFromJsonAsync<JsonElement>(Token);
                problem.GetProperty("title").GetString().Should().Be(
                    protocol.GetProperty("cursorError").GetProperty("title").GetString(),
                    label);
            }
            else
            {
                response.StatusCode.Should().Be(HttpStatusCode.OK, label);
                var effectiveCursor = rawHeader is not null
                    ? long.Parse(rawHeader, CultureInfo.InvariantCulture)
                    : rawQuery is not null
                        ? long.Parse(rawQuery, CultureInfo.InvariantCulture)
                        : 0L;
                var body = await response.Content.ReadAsStringAsync(Token);
                var replayed = ParseWireEvents(body);
                replayed.Should().Equal([.. allEvents.Where(item => item.Seq > effectiveCursor)]);
            }
        }

        var caughtUpRaw = await ReadRawStream(
            owner.CookieHeader,
            eventsPath,
            finishedRun.LastEventSeq.ToString(CultureInfo.InvariantCulture));
        ParseWireEvents(caughtUpRaw).Should().BeEmpty();
    }

    #endregion

    #region SSE Authorization And Revocation

    [Fact]
    public async Task Authorization_bearer_cookie_precedence_tenancy_and_revocation_match_the_shared_SSE_fixture()
    {
        using var fixtures = await LoadSseFixtures();
        var cases = fixtures.RootElement.GetProperty("authorizationAndErrors");

        var ownerPerson = await SeedPerson("alice");
        var owner = NewClient();
        (await owner.SignIn(ownerPerson.Email, ownerPerson.Password)).EnsureSuccessStatusCode();
        var nativeResponse = await owner.Post("/api/native/session");
        nativeResponse.StatusCode.Should().Be(HttpStatusCode.OK);
        var nativePayload = await nativeResponse.Content.ReadFromJsonAsync<JsonElement>(Token);
        var activeBearer = nativePayload.GetProperty("accessToken").GetString()!;

        // Separate cookie + native bearer session dedicated to mid-stream sign-out revocation:
        var revocableOwner = NewClient();
        (await revocableOwner.SignIn(ownerPerson.Email, ownerPerson.Password)).EnsureSuccessStatusCode();
        var revocableNative = await (await revocableOwner.Post("/api/native/session")).Content.ReadFromJsonAsync<JsonElement>(Token);
        var revocableBearer = revocableNative.GetProperty("accessToken").GetString()!;

        var memberCredentials = await SeedMember(ownerPerson.SpaceId, "member", MembershipRole.Member);
        var sameSpaceMember = NewClient();
        (await sameSpaceMember.SignIn(memberCredentials.Email, memberCredentials.Password)).EnsureSuccessStatusCode();

        var outsiderPerson = await SeedPerson("outsider");
        var outsider = NewClient();
        (await outsider.SignIn(outsiderPerson.Email, outsiderPerson.Password)).EnsureSuccessStatusCode();

        var space = $"/api/spaces/{ownerPerson.SpaceId}";
        var connection = await PostFor<ModelConnectionSummary>(
            owner,
            $"{space}/model-connections",
            new CreateModelConnectionRequest(ScriptedModelProvider.ConnectionKind, "Scripted", null, null, "scripted"));
        var lead = await PostFor<BotSummary>(
            owner,
            $"{space}/bots",
            new CreateBotRequest("Lead", "Work.", connection.Id, null));
        var helper = await PostFor<BotSummary>(
            owner,
            $"{space}/bots",
            new CreateBotRequest("Helper", "Assist.", connection.Id, null, lead.Id));
        await Grant(ownerPerson, lead.Id, DelegateTool.Name);
        await Grant(ownerPerson, lead.Id, "test.gate");

        // 1. Private thread run held at gate to prove mid-stream native bearer revocation on sign-out:
        var privateThread = await PostFor<ThreadSummary>(
            owner,
            $"{space}/bots/{lead.Id}/threads",
            new CreateThreadRequest(null));
        script.Then([new ToolCallOutput("g1", "test_gate")], [new TextOutput("After sign-out secret reply.")]);
        var privateSent = await PostFor<SendMessageResponse>(
            owner,
            $"{space}/threads/{privateThread.Id}/messages",
            new SendMessageRequest("Private question"));
        var privateRunId = privateSent.Run.Id;

        using (var liveBearer = await SendRawStream(null, revocableBearer, $"{space}/runs/{privateRunId}/events", null))
        {
            liveBearer.StatusCode.Should().Be(HttpStatusCode.OK);
            await using var body = await liveBearer.Content.ReadAsStreamAsync(Token);
            using var reader = new StreamReader(body, Encoding.UTF8);
            var beforeRevoke = new StringBuilder();
            while (!beforeRevoke.ToString().Contains(RunEventTypes.ToolStarted, StringComparison.Ordinal))
            {
                beforeRevoke.Append(await reader.ReadLineAsync(Token).AsTask().WaitAsync(patience, Token)).Append('\n');
            }

            (await revocableOwner.Post("/api/sign-out")).StatusCode.Should().Be(HttpStatusCode.NoContent);
            gate.SetResult();
            var afterRevoke = new StringBuilder();
            while (await reader.ReadLineAsync(Token).AsTask().WaitAsync(patience, Token) is { } line)
            {
                afterRevoke.Append(line).Append('\n');
            }

            afterRevoke.ToString().Should().NotContain("After sign-out secret reply.");
        }

        await WaitForRun(owner, ownerPerson.SpaceId, privateRunId, "completed");

        // 2. Shared thread run with delegated child run:
        var sharedThread = await PostFor<ThreadSummary>(
            owner,
            $"{space}/bots/{lead.Id}/threads",
            new CreateThreadRequest(null));
        await ShareThread(ownerPerson, sharedThread.Id);
        var delegateArgs = JsonSerializer.Serialize(new { bot_id = helper.Id, task = "Shared task." });
        script.Then(
            [new ToolCallOutput("d2", DelegateTool.Name, delegateArgs)],
            [new TextOutput("Shared helper reply.")],
            [new TextOutput("Shared root reply.")]);
        var sharedSent = await PostFor<SendMessageResponse>(
            owner,
            $"{space}/threads/{sharedThread.Id}/messages",
            new SendMessageRequest("Shared question"));
        var sharedRunId = sharedSent.Run.Id;
        await WaitForRun(owner, ownerPerson.SpaceId, sharedRunId, "completed");
        var sharedEvents = ParseWireEvents(await ReadRawStream(owner.CookieHeader, $"{space}/runs/{sharedRunId}/events", null));
        var delegatedEvent = sharedEvents.Single(item => item.Type == RunEventTypes.DelegationStarted);
        var childRunId = RunEventTypes.Read<DelegationStarted>(delegatedEvent).ChildRunId;

        foreach (var entry in cases.EnumerateArray())
        {
            var caseName = entry.GetProperty("name").GetString()!;
            var targetSpaceId = entry.TryGetProperty("targetSpace", out var targetProp)
                && targetProp.GetString() == "outsider_space"
                ? outsiderPerson.SpaceId
                : ownerPerson.SpaceId;
            var visibility = entry.GetProperty("threadVisibility").GetString()!;
            var runId = visibility == "shared" ? sharedRunId : privateRunId;
            var routeKind = entry.GetProperty("route").GetString()!;
            var basePath = routeKind switch
            {
                "run_events" => $"/api/spaces/{targetSpaceId}/runs/{runId}/events",
                "child_run_events" => $"/api/spaces/{targetSpaceId}/runs/{childRunId}/events",
                "space_signals" => $"/api/spaces/{targetSpaceId}/stream",
                _ => throw new InvalidOperationException($"Unknown route kind {routeKind}"),
            };
            var queryAfter = entry.GetProperty("queryAfter").ValueKind == JsonValueKind.Null
                ? null
                : entry.GetProperty("queryAfter").GetString();
            var url = queryAfter is null ? basePath : $"{basePath}?after={Uri.EscapeDataString(queryAfter)}";
            var lastEventId = entry.GetProperty("lastEventId").ValueKind == JsonValueKind.Null
                ? null
                : entry.GetProperty("lastEventId").GetString();

            var (cookie, bearer) = ResolveActor(
                entry.GetProperty("actor").GetString()!,
                owner,
                activeBearer,
                revocableBearer,
                sameSpaceMember,
                outsider);

            using var response = await SendRawStream(cookie, bearer, url, lastEventId);
            var expectedStatus = entry.GetProperty("expectedStatus").GetInt32();
            ((int)response.StatusCode).Should().Be(expectedStatus, caseName);

            if (entry.GetProperty("expectedContentType").ValueKind != JsonValueKind.Null)
            {
                var expectedContentType = entry.GetProperty("expectedContentType").GetString()!;
                response.Content.Headers.ContentType!.MediaType.Should().Be(expectedContentType, caseName);
            }

            if (entry.TryGetProperty("expectedProblemTitle", out var expectedTitle))
            {
                var problem = await response.Content.ReadFromJsonAsync<JsonElement>(Token);
                problem.GetProperty("title").GetString().Should().Be(expectedTitle.GetString(), caseName);
            }
        }
    }

    #endregion

    #region Private Methods

    private static (string? Cookie, string? Bearer) ResolveActor(
        string actor,
        ApiClient owner,
        string activeBearer,
        string revokedBearer,
        ApiClient sameSpaceMember,
        ApiClient outsider) =>
        actor switch
        {
            "owner_cookie" => (owner.CookieHeader, null),
            "owner_bearer" => (null, activeBearer),
            "anonymous" => (null, null),
            "invalid_bearer_with_owner_cookie" => (owner.CookieHeader, "invalid-access-token"),
            "revoked_owner_bearer" => (null, revokedBearer),
            "same_space_member_cookie" => (sameSpaceMember.CookieHeader, null),
            "outsider_cookie" => (outsider.CookieHeader, null),
            _ => throw new InvalidOperationException($"Unknown fixture actor {actor}"),
        };

    private static JsonObject NormalizeOpenApi(JsonNode node)
    {
        var obj = node.AsObject();
        obj.Remove("servers");
        return obj;
    }

    private static string ClampFixtureCursor(string cursor, int maxValid)
    {
        if (int.TryParse(cursor, NumberStyles.None, CultureInfo.InvariantCulture, out var parsed) && parsed > maxValid)
        {
            return Math.Max(1, maxValid).ToString(CultureInfo.InvariantCulture);
        }

        return cursor;
    }

    private static void AssertSseHeaders(HttpResponseMessage response, JsonElement expectedHeaders)
    {
        response.Content.Headers.ContentType!.MediaType.Should().Be(
            expectedHeaders.GetProperty("Content-Type").GetString());
        response.Headers.CacheControl!.ToString().Should().Contain("no-cache").And.Contain("no-store");
        response.Headers.GetValues("X-Accel-Buffering").Single().Should().Be(
            expectedHeaders.GetProperty("X-Accel-Buffering").GetString());
    }

    private async Task<HttpResponseMessage> SendRawStream(
        string? cookieHeader,
        string? bearerToken,
        string path,
        string? lastEventId,
        bool presentEmptyLastEventId = false)
    {
        var http = NewOutsideClient();
        using var request = new HttpRequestMessage(HttpMethod.Get, path);
        request.Headers.Accept.ParseAdd("text/event-stream");

        if (!string.IsNullOrEmpty(cookieHeader))
        {
            request.Headers.TryAddWithoutValidation("Cookie", cookieHeader);
        }

        if (bearerToken is not null)
        {
            request.Headers.Authorization = new System.Net.Http.Headers.AuthenticationHeaderValue("Bearer", bearerToken);
        }

        if (presentEmptyLastEventId)
        {
            request.Headers.TryAddWithoutValidation(PresentEmptyLastEventId.Header, "1");
        }
        else if (lastEventId is not null)
        {
            request.Headers.TryAddWithoutValidation("Last-Event-ID", lastEventId);
        }

        return await http.SendAsync(request, HttpCompletionOption.ResponseHeadersRead, Token);
    }

    private async Task<string> ReadRawStream(string cookieHeader, string path, string? lastEventId)
    {
        using var response = await SendRawStream(cookieHeader, null, path, lastEventId);
        response.StatusCode.Should().Be(HttpStatusCode.OK);
        return await response.Content.ReadAsStringAsync(Token).WaitAsync(patience, Token);
    }

    private static List<RunEventResponse> ParseWireEvents(string raw)
    {
        List<RunEventResponse> parsed = [];
        using var stream = new MemoryStream(Encoding.UTF8.GetBytes(raw));

        foreach (var item in System.Net.ServerSentEvents.SseParser.Create(stream).Enumerate())
        {
            var stored = JsonSerializer.Deserialize<RunEventResponse>(item.Data, json)!;
            item.EventId.Should().Be(stored.Seq.ToString(CultureInfo.InvariantCulture));
            item.EventType.Should().Be(stored.Type);
            parsed.Add(stored);
        }

        return parsed;
    }

    private static int CountOccurrences(string text, string value) => text.Split(value).Length - 1;

    private static string ContractPath(params string[] relative)
    {
        var directory = new DirectoryInfo(AppContext.BaseDirectory);
        while (directory is not null && !File.Exists(Path.Combine(directory.FullName, "Drover.slnx")))
        {
            directory = directory.Parent;
        }

        directory.Should().NotBeNull("Drover.slnx must exist above the test output directory");
        string[] segments = [directory!.FullName, "contracts", "openapi", .. relative];
        return Path.Combine(segments);
    }

    private static async Task<JsonDocument> LoadSseFixtures() =>
        JsonDocument.Parse(await File.ReadAllBytesAsync(ContractPath("sse", "fixtures.json"), Token));

    private async Task Grant((string Email, string Password, Guid UserId, Guid SpaceId) person, Guid botId, string toolName)
    {
        await using var scope = Services.CreateAsyncScope();
        scope.ServiceProvider.GetRequiredService<TenantContext>().Set(person.SpaceId, person.UserId);
        await using var work = await scope.ServiceProvider.GetRequiredService<TenantScope>().Begin(Token);
        var db = scope.ServiceProvider.GetRequiredService<DroverDbContext>();
        var tool = await db.Tools.SingleAsync(found => found.Name == toolName, Token);
        db.ToolGrants.Add(new ToolGrant
        {
            BotId = botId,
            ToolId = tool.Id,
            Effect = GrantEffect.Allow,
            GrantedByUserId = person.UserId,
        });
        await db.SaveChangesAsync(Token);
        await work.Commit(Token);
    }

    private async Task ShareThread((string Email, string Password, Guid UserId, Guid SpaceId) person, Guid threadId)
    {
        await using var scope = Services.CreateAsyncScope();
        scope.ServiceProvider.GetRequiredService<TenantContext>().Set(person.SpaceId, person.UserId);
        await using var work = await scope.ServiceProvider.GetRequiredService<TenantScope>().Begin(Token);
        var db = scope.ServiceProvider.GetRequiredService<DroverDbContext>();
        await db.Threads.Where(found => found.Id == threadId)
            .ExecuteUpdateAsync(set => set.SetProperty(found => found.AudienceUserId, Audience.Everyone), Token);
        await work.Commit(Token);
    }

    private static async Task<T> PostFor<T>(ApiClient client, string path, object body)
    {
        var response = await client.Post(path, body);
        response.IsSuccessStatusCode.Should().BeTrue(await response.Content.ReadAsStringAsync(Token));
        return (await response.Content.ReadFromJsonAsync<T>(Token))!;
    }

    private static async Task<RunSummary> WaitForRun(ApiClient client, Guid spaceId, Guid runId, string status)
    {
        var watch = Stopwatch.StartNew();

        while (true)
        {
            var response = await client.Get($"/api/spaces/{spaceId}/runs/{runId}");
            var run = (await response.Content.ReadFromJsonAsync<RunSummary>(Token))!;

            if (run.Status == status)
            {
                return run;
            }

            (watch.Elapsed < patience).Should().BeTrue($"run {runId} should become {status}; it is {run.Status}");
            await Task.Delay(25, Token);
        }
    }

    #endregion

    #region Nested Types

    /// <summary>
    /// Presents an empty <c>Last-Event-ID</c> that the in-process test host would otherwise drop. A real Kestrel
    /// request keeps that empty value, and <c>RunStreamEndpoints</c> rejects it instead of falling through to
    /// <c>?after=</c>.
    /// </summary>
    private sealed class PresentEmptyLastEventId : IStartupFilter
    {
        #region Constants

        public const string Header = "X-Test-Empty-Last-Event-Id";

        #endregion

        #region Public Methods

        public Action<IApplicationBuilder> Configure(Action<IApplicationBuilder> next) =>
            app =>
            {
                app.Use(async (context, pipeline) =>
                {
                    if (context.Request.Headers.Remove(Header))
                    {
                        context.Request.Headers["Last-Event-ID"] = string.Empty;
                    }

                    await pipeline();
                });
                next(app);
            };

        #endregion
    }

    #endregion
}
