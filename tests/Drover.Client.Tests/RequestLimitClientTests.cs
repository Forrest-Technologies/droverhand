namespace Drover.Client.Tests;

public sealed class RequestLimitClientTests
{
    #region Private Fields

    private static readonly TimeSpan patience = TimeSpan.FromSeconds(5);

    private static readonly Guid spaceId = Guid.Parse("0196f1a0-0000-7000-8000-000000000001");

    private static readonly Guid botId = Guid.Parse("0196f1a0-0000-7000-8000-000000000002");

    private readonly FakeTimeProvider time = new();

    #endregion

    #region Public Methods

    [Fact]
    public async Task A_request_without_its_own_limit_runs_out_after_a_hundred_seconds_and_says_it_timed_out()
    {
        using var server = new HeldResponse();
        using var http = Client(server);
        var api = new DroverApi(http, timeProvider: time);
        var token = TestContext.Current.CancellationToken;

        var request = api.GetBotSandbox(spaceId, botId, token);
        time.Advance(TimeSpan.FromSeconds(99));
        server.RequestToken.IsCancellationRequested.Should().BeFalse();
        time.Advance(TimeSpan.FromSeconds(1));

        await AssertTimeout(request, token);
    }

    [Fact]
    public async Task A_sandbox_command_is_given_five_and_a_half_minutes()
    {
        using var server = new HeldResponse();
        using var http = Client(server);
        var api = new DroverApi(http, timeProvider: time);
        var token = TestContext.Current.CancellationToken;

        var request = api.RunBotSandboxCommand(spaceId, botId, "sleep 400", token);
        time.Advance(TimeSpan.FromSeconds(329));
        server.RequestToken.IsCancellationRequested.Should().BeFalse();
        time.Advance(TimeSpan.FromSeconds(1));

        await AssertTimeout(request, token);
    }

    [Theory]
    [InlineData("wake", 240)]
    [InlineData("refresh", 100)]
    [InlineData("input", 180)]
    [InlineData("rebuild", 240)]
    [InlineData("resume", 120)]
    [InlineData("pause", 120)]
    [InlineData("restart", 120)]
    [InlineData("turn-off", 120)]
    [InlineData("options", 100)]
    public async Task Each_sandbox_route_has_its_own_limit(string action, int seconds)
    {
        using var server = new HeldResponse();
        using var http = Client(server);
        var api = new DroverApi(http, timeProvider: time);
        var token = TestContext.Current.CancellationToken;

        var request = action switch
        {
            "wake" => (Task)api.GetBotSandboxScreen(spaceId, botId, wake: true, token),
            "refresh" => api.GetBotSandboxScreen(spaceId, botId, wake: false, token),
            "input" => api.SendBotSandboxInput(spaceId, botId, new("click", X: 1, Y: 1), token),
            "rebuild" => api.RebuildBotSandbox(spaceId, botId, token),
            "resume" => api.ResumeBotSandbox(spaceId, botId, token),
            "pause" => api.PauseBotSandbox(spaceId, botId, token),
            "restart" => api.RestartBotSandbox(spaceId, botId, token),
            "turn-off" => api.TurnOffBotSandbox(spaceId, botId, token),
            "options" => api.GetBotSandboxOptions(spaceId, botId, token),
            _ => throw new ArgumentOutOfRangeException(nameof(action)),
        };
        time.Advance(TimeSpan.FromSeconds(seconds - 1));
        server.RequestToken.IsCancellationRequested.Should().BeFalse();
        time.Advance(TimeSpan.FromSeconds(1));

        await AssertTimeout(request, token);
    }

    [Fact]
    public async Task A_buffered_response_is_still_limited_while_its_body_arrives()
    {
        using var server = new HeldResponse();
        using var http = Client(server);
        var api = new DroverApi(http, timeProvider: time);
        var token = TestContext.Current.CancellationToken;
        var body = new Pipe();
        server.Answer(new(HttpStatusCode.OK) { Content = new StreamContent(body.Reader.AsStream()) });

        var request = api.GetBotSandbox(spaceId, botId, token);
        time.Advance(TimeSpan.FromSeconds(100));

        await AssertTimeout(request, token);
        await body.Writer.CompleteAsync();
    }

    [Fact]
    public async Task A_request_the_caller_cancels_is_not_a_timeout()
    {
        using var server = new HeldResponse();
        using var http = Client(server);
        var api = new DroverApi(http, timeProvider: time);
        var token = TestContext.Current.CancellationToken;
        using var leaving = CancellationTokenSource.CreateLinkedTokenSource(token);

        var request = api.GetBotSandboxScreen(spaceId, botId, leaving.Token);
        await leaving.CancelAsync();

        var cancelled = await Assert.ThrowsAnyAsync<OperationCanceledException>(() => request.WaitAsync(patience, token));
        cancelled.InnerException.Should().NotBeOfType<TimeoutException>();
        server.RequestToken.IsCancellationRequested.Should().BeTrue();
    }

    [Fact]
    public async Task A_stream_with_no_headers_times_out_at_a_hundred_seconds()
    {
        using var server = new HeldResponse();
        using var http = Client(server);
        var api = new DroverApi(http, timeProvider: time);
        var token = TestContext.Current.CancellationToken;
        await using var events = api.WatchRun(spaceId, botId, cancellationToken: token).GetAsyncEnumerator(token);

        var next = events.MoveNextAsync().AsTask();
        time.Advance(TimeSpan.FromSeconds(100));

        await AssertTimeout(next, token);
    }

    [Fact]
    public async Task A_stream_is_limited_only_until_its_headers_arrive()
    {
        using var server = new HeldResponse();
        using var http = Client(server);
        var api = new DroverApi(http, timeProvider: time);
        var token = TestContext.Current.CancellationToken;
        var connected = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var body = new Pipe();
        server.Answer(new(HttpStatusCode.OK) { Content = new StreamContent(body.Reader.AsStream()) });
        await using var events = api.WatchRun(
            spaceId, botId, connected: () => connected.SetResult(), cancellationToken: token).GetAsyncEnumerator(token);

        var next = events.MoveNextAsync().AsTask();
        await connected.Task.WaitAsync(patience, token);
        time.Advance(TimeSpan.FromSeconds(150));
        server.RequestToken.IsCancellationRequested.Should().BeFalse();
        var frame = $"data: {{\"seq\":1,\"runId\":\"{botId}\",\"type\":\"{RunEventTypes.RunCompleted}\"}}\n\n";
        await body.Writer.WriteAsync(Encoding.UTF8.GetBytes(frame), token);
        await body.Writer.CompleteAsync();

        (await next.WaitAsync(patience, token)).Should().BeTrue();
        events.Current.Seq.Should().Be(1);
        (await events.MoveNextAsync()).Should().BeFalse();
    }

    [Fact]
    public async Task A_file_download_can_read_its_body_after_a_hundred_seconds()
    {
        using var server = new HeldResponse();
        using var http = Client(server);
        var api = new DroverApi(http, timeProvider: time);
        var token = TestContext.Current.CancellationToken;
        var body = new Pipe();
        server.Answer(new(HttpStatusCode.OK) { Content = new StreamContent(body.Reader.AsStream()) });
        using var response = await api.OpenConversationFile(api.FileAddress(spaceId, botId), token);
        await using var stream = await response.Content.ReadAsStreamAsync(token);
        using var output = new MemoryStream();

        var reading = stream.CopyToAsync(output, token);
        time.Advance(TimeSpan.FromSeconds(150));
        server.RequestToken.IsCancellationRequested.Should().BeFalse();
        await body.Writer.WriteAsync("sample file"u8.ToArray(), token);
        await body.Writer.CompleteAsync();
        await reading.WaitAsync(patience, token);

        Encoding.UTF8.GetString(output.ToArray()).Should().Be("sample file");
    }

    #endregion

    #region Private Methods

    // The test client sends only to an in-memory handler.
#pragma warning disable RS0030
    private static HttpClient Client(HeldResponse server) => new(server, disposeHandler: false)
    {
        BaseAddress = new("https://drover.test/"),
        Timeout = Timeout.InfiniteTimeSpan,
    };

#pragma warning restore RS0030

    private static async Task AssertTimeout(Task request, CancellationToken token)
    {
        var timedOut = await Assert.ThrowsAsync<TaskCanceledException>(() => request.WaitAsync(patience, token));
        timedOut.InnerException.Should().BeOfType<TimeoutException>();
        timedOut.Message.Should().Be("The request ran out of time.");
    }

    #endregion

    #region Nested Types

    private sealed class HeldResponse : HttpMessageHandler
    {
        #region Private Fields

        private readonly TaskCompletionSource<HttpResponseMessage> response =
            new(TaskCreationOptions.RunContinuationsAsynchronously);

        #endregion

        #region Properties

        public CancellationToken RequestToken { get; private set; }

        #endregion

        #region Public Methods

        public void Answer(HttpResponseMessage answer) => response.SetResult(answer);

        #endregion

        #region Overrides

        protected override Task<HttpResponseMessage> SendAsync(
            HttpRequestMessage request, CancellationToken cancellationToken)
        {
            RequestToken = cancellationToken;
            return response.Task.WaitAsync(cancellationToken);
        }

        #endregion
    }

    #endregion
}
