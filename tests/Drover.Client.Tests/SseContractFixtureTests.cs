namespace Drover.Client.Tests;

/// <summary>
/// Verifies <see cref="DroverApi.WatchRun"/>, <see cref="DroverApi.WatchSignals"/>, and <see cref="RunReducer"/>
/// against the shared wire-level Server-Sent Events fixtures in <c>contracts/openapi/sse/fixtures.json</c>.
/// </summary>
public sealed class SseContractFixtureTests
{
    #region Private Fields

    private static readonly JsonSerializerOptions json = new(JsonSerializerDefaults.Web);

    #endregion

    #region Public Methods

    [Fact]
    public async Task WatchRun_resumes_from_the_shared_delegation_cursor_fixture_and_ignores_child_completions()
    {
        using var document = LoadFixtures();
        var scenario = document.RootElement.GetProperty("cursorResumeAndDelegation");
        var spaceId = scenario.GetProperty("spaceId").GetGuid();
        var rootRunId = scenario.GetProperty("rootRunId").GetGuid();
        var expected = DeserializeEvents(scenario.GetProperty("expectedEvents"));
        var streams = scenario.GetProperty("streams");
        using var handler = new ScriptedSseHandler(
        [
            Sse(streams.GetProperty("disconnectAfterSeq26").GetString()!),
            Sse(streams.GetProperty("resumeAfterSeq26").GetString()!),
        ]);
        var api = new DroverApi(Http(handler));
        var drops = 0;
        List<RunEventResponse> delivered = [];

        await foreach (var stored in api.WatchRun(
            spaceId,
            rootRunId,
            dropped: _ => Interlocked.Increment(ref drops),
            cancellationToken: TestContext.Current.CancellationToken))
        {
            delivered.Add(stored);
        }

        drops.Should().Be(1, "the first leg dropped after seq 26 before the root run ended");
        handler.LastEventIds.Should().Equal("0", "26");
        delivered.Should().Equal(expected);
        delivered.Count(item => item.Type == RunEventTypes.RunCompleted).Should().Be(3);
        delivered[^1].RunId.Should().Be(rootRunId);
    }

    [Fact]
    public async Task WatchRun_closes_cleanly_when_already_caught_up_at_the_terminal_cursor()
    {
        using var document = LoadFixtures();
        var scenario = document.RootElement.GetProperty("cursorResumeAndDelegation");
        var spaceId = scenario.GetProperty("spaceId").GetGuid();
        var rootRunId = scenario.GetProperty("rootRunId").GetGuid();
        var terminalSeq = scenario.GetProperty("terminalRootSeq").GetInt64();
        var summary = new RunSummary(
            rootRunId,
            Guid.CreateVersion7(),
            Guid.CreateVersion7(),
            rootRunId,
            "completed",
            null,
            null,
            0,
            terminalSeq,
            new UsageTotals(0, 0, 0, 0m),
            DateTimeOffset.UnixEpoch,
            DateTimeOffset.UnixEpoch);
        using var handler = new ScriptedSseHandler(
            [Sse(scenario.GetProperty("streams").GetProperty("caughtUpAtSeq39").GetString()!)],
            summary);
        var api = new DroverApi(Http(handler));
        var drops = 0;
        List<RunEventResponse> delivered = [];

        await foreach (var stored in api.WatchRun(
            spaceId,
            rootRunId,
            afterSeq: terminalSeq,
            dropped: _ => Interlocked.Increment(ref drops),
            cancellationToken: TestContext.Current.CancellationToken))
        {
            delivered.Add(stored);
        }

        delivered.Should().BeEmpty();
        drops.Should().Be(0, "an empty stream for an already-completed run at lastEventSeq is not a drop");
        handler.LastEventIds.Should().Equal("39");
    }

    [Theory]
    [InlineData("overlappingReconnect")]
    [InlineData("fullDuplicateReplayWithoutServerCursor")]
    public async Task WatchRun_and_RunReducer_drop_duplicate_wire_frames_and_discarded_steps(string replayCase)
    {
        using var document = LoadFixtures();
        var scenario = document.RootElement.GetProperty("duplicateAndRestartReplay");
        var spaceId = scenario.GetProperty("spaceId").GetGuid();
        var rootRunId = scenario.GetProperty("rootRunId").GetGuid();
        var expected = DeserializeEvents(scenario.GetProperty("expectedEvents"));
        var branch = scenario.GetProperty(replayCase);
        var expectedCursors = branch.GetProperty("expectedOutgoingLastEventIds")
            .EnumerateArray()
            .Select(item => item.GetString())
            .ToList();
        var responses = branch.GetProperty("connections")
            .EnumerateArray()
            .Select(item => Sse(item.GetString()!))
            .ToArray();

        using var handler = new ScriptedSseHandler(responses);
        var api = new DroverApi(Http(handler));
        var view = RunView.Start(rootRunId);
        List<RunEventResponse> delivered = [];

        await foreach (var stored in api.WatchRun(
            spaceId,
            rootRunId,
            cancellationToken: TestContext.Current.CancellationToken))
        {
            delivered.Add(stored);
            view = RunReducer.Apply(view, stored);
        }

        handler.LastEventIds.Should().Equal(expectedCursors);
        delivered.Should().Equal(expected, "every sequence number arrives once, in order, despite wire duplicates");
        view.Status.Should().Be("completed");
        view.LastSeq.Should().Be(expected[^1].Seq);
        var expectedTexts = scenario.GetProperty("finalAssistantTexts")
            .EnumerateArray()
            .Select(item => item.GetString()!)
            .ToList();
        var actualTexts = view.Messages
            .Select(message => message.Parts[0].Text)
            .ToList();
        actualTexts.Should().Equal(expectedTexts);
        var discarded = scenario.GetProperty("discardedMessageText").GetString()!;
        view.Messages.SelectMany(message => message.Parts)
            .Should()
            .NotContain(part => part.Text != null && part.Text.Contains(discarded, StringComparison.Ordinal));
    }

    [Fact]
    public async Task WatchSignals_reads_frames_without_ids_and_emits_reconnected_between_connections()
    {
        using var document = LoadFixtures();
        var scenario = document.RootElement.GetProperty("spaceSignalsNoReplay");
        var spaceId = scenario.GetProperty("spaceId").GetGuid();
        var expectedKinds = scenario.GetProperty("expectedDeliveredKinds")
            .EnumerateArray()
            .Select(item => item.GetString()!)
            .ToList();
        var responses = scenario.GetProperty("connections")
            .EnumerateArray()
            .Select(item => Sse(item.GetString()!))
            .ToArray();

        using var handler = new ScriptedSseHandler(responses);
        var api = new DroverApi(Http(handler));
        using var stop = CancellationTokenSource.CreateLinkedTokenSource(TestContext.Current.CancellationToken);
        List<string> kinds = [];

        await foreach (var signal in api.WatchSignals(spaceId, cancellationToken: stop.Token))
        {
            kinds.Add(signal.Kind);
            if (kinds.Count == expectedKinds.Count)
            {
                await stop.CancelAsync();
                break;
            }
        }

        kinds.Should().Equal(expectedKinds);
        handler.LastEventIds.Should().Equal([null, null], "signal streams never replay or send Last-Event-ID");
    }

    [Theory]
    [InlineData("anonymous_rejected_401", HttpStatusCode.Unauthorized)]
    [InlineData("same_space_member_on_private_thread_hidden_404", HttpStatusCode.NotFound)]
    [InlineData("negative_query_cursor_rejected_400", HttpStatusCode.BadRequest)]
    public async Task WatchRun_surfaces_authorization_and_cursor_refusals_without_reconnecting(
        string caseName,
        HttpStatusCode expectedStatus)
    {
        using var document = LoadFixtures();
        var entry = document.RootElement.GetProperty("authorizationAndErrors")
            .EnumerateArray()
            .Single(candidate => candidate.GetProperty("name").GetString() == caseName);
        var status = (HttpStatusCode)entry.GetProperty("expectedStatus").GetInt32();
        status.Should().Be(expectedStatus);
        var title = entry.TryGetProperty("expectedProblemTitle", out var problemTitle)
            ? problemTitle.GetString()
            : "Refused";

        using var handler = new ScriptedSseHandler([Problem(status, title!)]);
        var api = new DroverApi(Http(handler));
        var spaceId = Guid.Parse("0196f1a0-0000-7000-8000-000000000001");
        var runId = Guid.Parse("0196f1a0-0000-7000-8000-0000000000a1");

        var act = async () =>
        {
            await foreach (var _ in api.WatchRun(spaceId, runId, cancellationToken: TestContext.Current.CancellationToken))
            {
            }
        };

        var thrown = await act.Should().ThrowAsync<DroverApiException>();
        thrown.Which.StatusCode.Should().Be(expectedStatus);
        handler.StreamAttemptCount.Should().Be(1, "4xx refusals must fail immediately without reconnect loops");
    }

    #endregion

    #region Private Methods

    // The banned constructor guards outbound calls in the product. This client reaches only the fixture handler.
#pragma warning disable RS0030
    private static HttpClient Http(HttpMessageHandler handler) =>
        new(handler) { BaseAddress = new Uri("https://drover.test/") };
#pragma warning restore RS0030

    private static JsonDocument LoadFixtures()
    {
        var directory = new DirectoryInfo(AppContext.BaseDirectory);
        while (directory is not null && !File.Exists(Path.Combine(directory.FullName, "Drover.slnx")))
        {
            directory = directory.Parent;
        }

        directory.Should().NotBeNull("the repository root holding Drover.slnx must exist above the test output");
        var path = Path.Combine(directory!.FullName, "contracts", "openapi", "sse", "fixtures.json");
        return JsonDocument.Parse(File.ReadAllBytes(path));
    }

    private static List<RunEventResponse> DeserializeEvents(JsonElement array) =>
        JsonSerializer.Deserialize<List<RunEventResponse>>(array.GetRawText(), json)!;

    private static Func<HttpResponseMessage> Sse(string raw) =>
        () =>
        {
            var content = new StringContent(raw, Encoding.UTF8);
            content.Headers.ContentType = new MediaTypeHeaderValue("text/event-stream");
            var response = new HttpResponseMessage(HttpStatusCode.OK) { Content = content };
            response.Headers.CacheControl = new CacheControlHeaderValue { NoCache = true, NoStore = true };
            response.Headers.TryAddWithoutValidation("X-Accel-Buffering", "no");
            return response;
        };

    private static Func<HttpResponseMessage> Problem(HttpStatusCode status, string title) =>
        () =>
        {
            var body = JsonSerializer.Serialize(new { status = (int)status, title }, json);
            var content = new StringContent(body, Encoding.UTF8);
            content.Headers.ContentType = new MediaTypeHeaderValue("application/problem+json");
            return new HttpResponseMessage(status) { Content = content };
        };

    #endregion

    #region Nested Types

    private sealed class ScriptedSseHandler(
        IReadOnlyList<Func<HttpResponseMessage>> streamResponses,
        RunSummary? runSummary = null) : HttpMessageHandler
    {
        #region Private Fields

        private int nextIndex;

        #endregion

        #region Properties

        public List<string?> LastEventIds { get; } = [];

        public int StreamAttemptCount => Volatile.Read(ref nextIndex);

        #endregion

        #region Protected Methods

        protected override Task<HttpResponseMessage> SendAsync(
            HttpRequestMessage request,
            CancellationToken cancellationToken)
        {
            var path = request.RequestUri!.AbsolutePath;
            if (!path.EndsWith("/events", StringComparison.Ordinal)
                && !path.EndsWith("/stream", StringComparison.Ordinal))
            {
                if (runSummary is not null)
                {
                    var jsonBody = JsonSerializer.Serialize(runSummary, json);
                    var content = new StringContent(jsonBody, Encoding.UTF8);
                    content.Headers.ContentType = new MediaTypeHeaderValue("application/json");
                    return Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK) { Content = content });
                }

                return Task.FromResult(new HttpResponseMessage(HttpStatusCode.NotFound));
            }

            request.Headers.Accept.Select(item => item.MediaType).Should().Contain("text/event-stream");
            var header = request.Headers.TryGetValues("Last-Event-ID", out var values) ? values.Single() : null;
            LastEventIds.Add(header);

            var index = Interlocked.Increment(ref nextIndex) - 1;
            if (index >= streamResponses.Count)
            {
                return Task.FromResult(new HttpResponseMessage(HttpStatusCode.ServiceUnavailable));
            }

            return Task.FromResult(streamResponses[index]());
        }

        #endregion
    }

    #endregion
}
