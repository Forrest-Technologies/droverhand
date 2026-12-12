namespace Drover.Adapters.Tests;

public sealed class HonchoMemoryProviderTests : MemoryProviderConformance
{
    #region Properties

    private static CancellationToken Token => TestContext.Current.CancellationToken;

    #endregion

    #region Public Methods

    [Fact]
    public async Task Only_distinct_rendered_facts_spend_the_allowance()
    {
        const string First = "Use the private \"release\" channel.";
        const string Second = "Except for public announcements.";
        var representation = $"{First}\nUse  the private\t\"release\" channel.\n{Second}";
        using var fixture = new HonchoFixture
        {
            Response = JsonSerializer.Serialize(new { representation }),
        };
        using var provider = Provider(fixture);
        var scope = NewScope();
        var allowance = RecallTextBudget.FactsCharacters([First, Second]);

        var recall = await provider.Recall(scope, new MemoryRecallRequest(null, allowance, [scope.ThreadId]), Token);

        recall!.Facts.Should().Equal(First, Second);
        recall.OmittedFacts.Should().Be(0);
        var memory = new RecalledServiceMemory([First, $"  {First}", Second, Second.ToLowerInvariant()], null, 1000);
        var fit = ServiceRecall.Fit(memory);
        fit.Shown.Should().Equal(First, Second, Second.ToLowerInvariant());
        fit.LeftOut.Should().Be(0);
    }

    [Fact]
    public async Task A_warm_write_and_a_recall_with_drovers_source_ids_each_make_one_request()
    {
        using var fixture = new HonchoFixture();
        using var provider = Provider(fixture);
        var scope = NewScope();
        var first = new MemoryTurn(MemorySpeaker.Person, "My meeting is on Friday.", DateTimeOffset.UnixEpoch);
        var second = new MemoryTurn(MemorySpeaker.Bot, "I will remember Friday.", first.At.AddSeconds(1));

        await provider.Remember(scope, [first], Token);
        fixture.Requests.Clear();
        await provider.Remember(scope, [first, second], Token);

        var write = fixture.Requests.Should().ContainSingle().Subject;
        write.Path.Should().EndWith($"/sessions/{scope.ThreadId:N}/messages");
        var authors = write.Body.GetProperty("messages").EnumerateArray()
            .Select(item => item.GetProperty("peer_id").GetString());
        authors.Should().Equal(scope.PersonId.ToString("N"), scope.BotId.ToString("N"));

        fixture.Requests.Clear();
        var recall = await provider.Recall(scope with { ThreadId = Guid.CreateVersion7() },
            new MemoryRecallRequest("When is the meeting?", 4000, [scope.ThreadId]), Token);

        recall?.Facts.Should().ContainSingle().Which.Should().Contain("Friday");
        var query = fixture.Requests.Should().ContainSingle().Subject;
        query.Path.Should().EndWith($"/peers/{scope.BotId:N}/representation");
        query.Body.GetProperty("target").GetString().Should().Be(scope.PersonId.ToString("N"));
        query.Body.GetProperty("search_query").GetString().Should().Be("When is the meeting?");
        query.Body.GetProperty("search_top_k").GetInt32().Should().Be(8);
        query.Body.GetProperty("include_most_frequent").GetBoolean().Should().BeTrue();
        query.Body.GetProperty("max_conclusions").GetInt32().Should().Be(25);
        query.Body.GetProperty("filters").GetProperty("session_id")[0].GetString()
            .Should().Be(scope.ThreadId.ToString("N"));
        query.Path.Should().NotContain("meeting");
    }

    [Fact]
    public async Task Recall_keeps_newest_observations_and_leaves_oversize_reporting_to_the_runtime()
    {
        var representation = """
            ## Explicit Observations

            [2026-12-09 14:12:00] An older fact.
            [2026-12-09 16:45:00] The newest standing rule must remain visible even when this observation exceeds the run allowance by itself.
            Exception: a release manager may commit after explicit approval.

            This unindented qualifier remains part of the newest rule.
            [1111111111111111111] This digit-prefixed qualifier is not a timestamp.

            ## Deductive Observations

            [2026-12-09 15:30:00] A derived fact.
               Premises:
               - One premise.
            """;
        using var fixture = new HonchoFixture
        {
            Response = JsonSerializer.Serialize(new { representation }),
        };
        using var provider = Provider(fixture);
        var scope = NewScope();

        var recall = await provider.Recall(
            scope,
            new MemoryRecallRequest("standing rule", 400, [scope.ThreadId]),
            Token);

        recall.Should().NotBeNull();
        recall!.Summary.Should().BeNull();
        recall.Facts.Should().ContainSingle();
        recall.Facts[0].Should().StartWith("[2026-12-09 16:45:00]");
        recall.Facts[0].Should()
            .Contain("Exception: a release manager")
            .And.Contain("unindented qualifier")
            .And.Contain("digit-prefixed qualifier");
        recall.OmittedFacts.Should().Be(2);

        var memory = new RecalledServiceMemory(recall.Facts, recall.Summary, 400, recall.OmittedFacts);
        var fitted = ServiceRecall.Fit(memory);
        fitted.Shown.Should().ContainSingle();
        fitted.Shown[0].Should().StartWith("[2026-12-09 16:45:00]");
        fitted.LeftOut.Should().Be(2);
        ServiceRecall.ToMessage(memory)!.Text.Should().Contain("2 recalled facts did not fit");
    }

    [Fact]
    public async Task Notice_reservation_keeps_a_fitting_fallback_when_the_newest_fact_no_longer_fits()
    {
        const int Allowance = 400;
        var newest = new string('n', 354);
        var fallback = new string('f', 38);
        var representation = $"""
            ## Explicit Observations

            [2026-12-09 16:45:00] {newest}
            [2026-12-09 14:12:00] {fallback}
            """;
        using var fixture = new HonchoFixture
        {
            Response = JsonSerializer.Serialize(new { representation }),
        };
        using var provider = Provider(fixture);
        var scope = NewScope();

        var recall = await provider.Recall(
            scope,
            new MemoryRecallRequest("fallback", Allowance, [scope.ThreadId]),
            Token);

        recall.Should().NotBeNull();
        RecallTextBudget.FactLineCharacters($"[2026-12-09 16:45:00] {newest}").Should().Be(380);
        RecallTextBudget.FactLineCharacters($"[2026-12-09 14:12:00] {fallback}").Should().Be(64);
        recall!.Facts.Should().ContainSingle().Which.Should().EndWith(fallback);
        recall.OmittedFacts.Should().Be(1);
        ServiceRecall.ToMessage(
                new RecalledServiceMemory(recall.Facts, recall.Summary, Allowance, recall.OmittedFacts))!.Text
            .Should().Contain(fallback).And.Contain("1 recalled fact did not fit");
    }

    [Fact]
    public async Task Quote_heavy_recall_keeps_the_rendered_memory_inside_the_allowance()
    {
        const int Allowance = 400;
        var representation = $"""
            ## Explicit Observations

            [2026-12-09 16:45:00] {new string('"', 350)}
            [2026-12-09 14:12:00] This older fact is short enough to fit the rendered allowance.
            """;
        using var fixture = new HonchoFixture
        {
            Response = JsonSerializer.Serialize(new { representation }),
        };
        using var provider = Provider(fixture);
        var scope = NewScope();

        var recall = await provider.Recall(
            scope,
            new MemoryRecallRequest("quotes", Allowance, [scope.ThreadId]),
            Token);

        recall.Should().NotBeNull();
        recall!.Facts.Should().ContainSingle().Which.Should().Contain("older fact is short enough");
        recall.OmittedFacts.Should().Be(1);
        var message = ServiceRecall.ToMessage(
            new RecalledServiceMemory(recall.Facts, recall.Summary, Allowance, recall.OmittedFacts))!;
        var dynamicStart = message.Text.IndexOf("\n\n", StringComparison.Ordinal) + 2;
        var renderedMemory = message.Text[dynamicStart..];
        renderedMemory.Length.Should().BeLessThanOrEqualTo(Allowance);
        renderedMemory.Should().Contain("recalled fact did not fit");
    }

    [Fact]
    public async Task A_one_conclusion_recall_reserves_the_slot_for_recency()
    {
        using var fixture = new HonchoFixture();
        using var provider = Provider(fixture);
        var scope = NewScope();
        await provider.Remember(
            scope,
            [new MemoryTurn(MemorySpeaker.Person, "Newest fact.", DateTimeOffset.UnixEpoch)],
            Token);
        fixture.Requests.Clear();

        await provider.Recall(scope, new MemoryRecallRequest("semantic query", 119, [scope.ThreadId]), Token);

        var query = fixture.Requests.Should().ContainSingle().Subject.Body;
        query.GetProperty("search_query").ValueKind.Should().Be(JsonValueKind.Null);
        query.GetProperty("search_top_k").ValueKind.Should().Be(JsonValueKind.Null);
        query.GetProperty("include_most_frequent").GetBoolean().Should().BeFalse();
        query.GetProperty("max_conclusions").GetInt32().Should().Be(1);
    }

    [Fact]
    public async Task Long_messages_are_split_at_a_unicode_boundary_in_order()
    {
        using var fixture = new HonchoFixture();
        using var provider = Provider(fixture);
        var scope = NewScope();
        var text = $"{new string('a', 24_999)}🍵{new string('b', 25_000)}";

        await provider.Remember(scope, [new MemoryTurn(MemorySpeaker.Person, text, DateTimeOffset.UnixEpoch)], Token);

        var batch = fixture.Requests[1].Body.GetProperty("messages").EnumerateArray()
            .Select(item => item.GetProperty("content").GetString()).ToArray();
        batch.Should().HaveCount(3);
        batch[0].Should().HaveLength(24_999);
        string.Concat(batch).Should().Be(text);
    }

    [Fact]
    public async Task Forget_person_drains_multiple_pages_before_deleting_the_workspace()
    {
        using var fixture = new HonchoFixture();
        using var provider = Provider(fixture);
        var scope = NewScope();

        for (var index = 0; index < 27; index++)
        {
            await provider.Remember(scope with { ThreadId = Guid.CreateVersion7() },
                [new MemoryTurn(MemorySpeaker.Person, "Delete this.", DateTimeOffset.UnixEpoch)], Token);
        }

        fixture.Requests.Clear();
        await provider.ForgetPerson(new MemoryPersonScope(scope.SpaceId, scope.PersonId), Token);

        fixture.Requests.Count(request => request.Path.Contains("/sessions/list", StringComparison.Ordinal)).Should().Be(3);
        fixture.Requests.Count(request =>
            request.Method == HttpMethod.Delete && request.Path.Contains("/sessions/", StringComparison.Ordinal)).Should().Be(27);
        fixture.Requests[^1].Method.Should().Be(HttpMethod.Delete);
        fixture.Requests[^1].Path.Should().NotContain("/sessions");
    }

    [Fact]
    public async Task An_oversize_body_is_refused_without_echoing_its_contents()
    {
        using var fixture = new HonchoFixture { Response = new string('x', 1000) };
        using var provider = Provider(fixture, maxResponseBytes: 512);

        var recall = () => provider.Recall(NewScope(), new MemoryRecallRequest("private", 4000), Token);

        var failure = (await recall.Should().ThrowAsync<MemoryProviderException>()).Which;
        failure.Failure.Should().Be(MemoryFailure.Rejected);
        failure.Message.Should().Contain("larger").And.NotContain("private");
    }

    [Fact]
    public async Task A_slow_response_uses_the_adapters_timeout()
    {
        using var fixture = new HonchoFixture { Stall = true };
        using var provider = Provider(fixture, timeoutSeconds: 1);

        var recall = () => provider.Recall(NewScope(), new MemoryRecallRequest(null, 4000), Token);

        var failure = (await recall.Should().ThrowAsync<MemoryProviderException>()).Which;
        failure.Failure.Should().Be(MemoryFailure.Unreachable);
        failure.Message.Should().Contain("too long");
    }

    [Fact]
    public async Task A_missing_base_url_stops_the_host_at_start()
    {
        var builder = Host.CreateApplicationBuilder();
        builder.Services.AddHonchoMemory(_ => { });
        using var host = builder.Build();

        var start = () => host.StartAsync(Token);

        await start.Should().ThrowAsync<OptionsValidationException>().WithMessage("*Drover:Memory:Honcho:BaseUrl*");
    }

    #endregion

    #region Protected Methods

    protected override Task<MemoryProviderUnderTest> CreateProvider(string apiKey)
    {
        var fixture = new HonchoFixture();
        var provider = Provider(fixture, apiKey);
        return Task.FromResult(new MemoryProviderUnderTest(
            provider,
            apiKey,
            () => fixture.Identifiers,
            failure => fixture.Failure = failure,
            () =>
            {
                provider.Dispose();
                fixture.Dispose();
                return ValueTask.CompletedTask;
            }));
    }

    #endregion

    #region Private Methods

    private static HonchoMemoryProvider Provider(
        HonchoFixture fixture,
        string? apiKey = null,
        int maxResponseBytes = 1024 * 1024,
        int timeoutSeconds = 10) =>
        new(new FixtureHttpClientFactory(fixture), Options.Create(new HonchoOptions
        {
            BaseUrl = "https://honcho.example.test",
            ApiKey = apiKey,
            MaxResponseBytes = maxResponseBytes,
            RequestTimeoutSeconds = timeoutSeconds,
        }));

    private static MemoryScope NewScope() =>
        new(Guid.CreateVersion7(), Guid.CreateVersion7(), Guid.CreateVersion7(), Guid.CreateVersion7());

    #endregion
}


/// <summary>Hand-written v3 fixture. Deleted sessions keep their stored conclusions until the workspace is purged.</summary>
internal sealed class HonchoFixture : HttpMessageHandler
{
    #region Private Fields

    private readonly Dictionary<string, Dictionary<string, Session>> workspaces = [];

    #endregion

    #region Properties

    public List<WireRequest> Requests { get; } = [];

    public List<string> Identifiers { get; } = [];

    public MemoryFailure? Failure { get; set; }

    public string? Response { get; init; }

    public bool Stall { get; init; }

    #endregion

    #region Interface Implementations

    protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
    {
        if (Stall)
        {
            await Task.Delay(Timeout.InfiniteTimeSpan, cancellationToken);
        }

        if (Failure is { } failure)
        {
            return Json(failure switch
            {
                MemoryFailure.InvalidKey => HttpStatusCode.Unauthorized,
                MemoryFailure.RetryLater => HttpStatusCode.TooManyRequests,
                MemoryFailure.OutOfCredit => HttpStatusCode.PaymentRequired,
                MemoryFailure.Unreachable => HttpStatusCode.ServiceUnavailable,
                _ => HttpStatusCode.BadRequest,
            }, new { detail = request.Headers.Authorization?.Parameter });
        }

        if (Response is not null)
        {
            return new HttpResponseMessage(HttpStatusCode.OK) { Content = new StringContent(Response) };
        }

        var uri = request.RequestUri!;
        var path = uri.AbsolutePath.Split('/', StringSplitOptions.RemoveEmptyEntries);
        using var document = request.Content is { } content
            ? JsonDocument.Parse(await content.ReadAsStringAsync(cancellationToken))
            : null;
        var body = document?.RootElement.Clone() ?? default;
        Requests.Add(new WireRequest(request.Method, uri.PathAndQuery, body));
        Identifiers.Add(path[2]);
        return Route(request.Method, path, body);
    }

    #endregion

    #region Private Methods

    private HttpResponseMessage Route(HttpMethod method, string[] path, JsonElement body)
    {
        var workspace = path[2];
        if (method == HttpMethod.Post && path is [_, _, _, "sessions"])
        {
            if (!workspaces.TryGetValue(workspace, out var sessions))
            {
                sessions = [];
                workspaces.Add(workspace, sessions);
            }

            var thread = body.GetProperty("id").GetString()!;
            var peers = body.GetProperty("peers").EnumerateObject().ToArray();
            var bot = peers.Single(peer => peer.Value.GetProperty("observe_others").GetBoolean()).Name;
            Identifiers.Add(thread);
            Identifiers.AddRange(peers.Select(peer => peer.Name));
            sessions.TryAdd(thread, new Session(bot));
            return Json(HttpStatusCode.OK, new { id = thread });
        }

        if (!workspaces.TryGetValue(workspace, out var stored))
        {
            return new HttpResponseMessage(HttpStatusCode.NotFound);
        }

        if (method == HttpMethod.Delete && path.Length == 3)
        {
            if (stored.Values.Any(session => session.Active))
            {
                return new HttpResponseMessage(HttpStatusCode.Conflict);
            }

            workspaces.Remove(workspace);
            return new HttpResponseMessage(HttpStatusCode.Accepted);
        }

        if (method == HttpMethod.Post && path is [_, _, _, "sessions", "list"])
        {
            var filter = body.TryGetProperty("filters", out var filters) ? filters.GetProperty("id").GetString() : null;
            var items = stored.Where(entry => entry.Value.Active && (filter is null || entry.Key == filter))
                .Take(25).Select(entry => new { id = entry.Key }).ToArray();
            return Json(HttpStatusCode.OK, new { items });
        }

        if (method == HttpMethod.Post && path is [_, _, _, "peers", var observer, "representation"])
        {
            var target = body.GetProperty("target").GetString()!;
            var ids = body.GetProperty("filters").GetProperty("session_id").EnumerateArray()
                .Select(id => id.GetString()!).ToArray();
            Identifiers.Add(observer);
            Identifiers.Add(target);
            Identifiers.AddRange(ids);

            // Deliberately ignore Active here. Honcho's stored facts can outlive the session's active status.
            var remembered = ids
                .Where(id => stored.TryGetValue(id, out var session) && session.Bot == observer)
                .SelectMany(id => stored[id].Messages)
                .Where(message => message.Peer == target)
                .Select(message => message.Text);
            return Json(HttpStatusCode.OK, new { representation = string.Join("\n", remembered) });
        }

        if (path.Length < 5 || !stored.TryGetValue(path[4], out var threadSession) || !threadSession.Active)
        {
            return new HttpResponseMessage(HttpStatusCode.NotFound);
        }

        Identifiers.Add(path[4]);
        if (method == HttpMethod.Delete && path.Length == 5)
        {
            threadSession.Active = false;
            return new HttpResponseMessage(HttpStatusCode.Accepted);
        }

        if (method == HttpMethod.Post && path is [_, _, _, "sessions", _, "messages"])
        {
            foreach (var message in body.GetProperty("messages").EnumerateArray())
            {
                var peer = message.GetProperty("peer_id").GetString()!;
                Identifiers.Add(peer);
                threadSession.Messages.Add((peer, message.GetProperty("content").GetString()!));
            }

            return Json(HttpStatusCode.Created, Array.Empty<object>());
        }

        return new HttpResponseMessage(HttpStatusCode.MethodNotAllowed);
    }

    private static HttpResponseMessage Json(HttpStatusCode status, object body) =>
        new(status) { Content = new StringContent(JsonSerializer.Serialize(body)) };

    #endregion

    #region Types

    internal sealed record WireRequest(HttpMethod Method, string Path, JsonElement Body);

    private sealed class Session(string bot)
    {
        #region Properties

        public string Bot => bot;

        public bool Active { get; set; } = true;

        public List<(string Peer, string Text)> Messages { get; } = [];

        #endregion
    }

    #endregion
}
