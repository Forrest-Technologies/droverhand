namespace Drover.Connector.Tests;

/// <summary>
/// <see cref="ConnectorApi"/>, <see cref="ConnectorLoop"/>, the token file and the command line's switches against the
/// in-process <see cref="FakeServer"/>, with real jobs in a temporary folder.
/// </summary>
public sealed class ConnectorLoopTests : IDisposable
{
    #region Private Fields

    private readonly TempFolder temp = new();

    #endregion

    #region Public Methods

    public void Dispose() => temp.Dispose();

    #endregion

    #region Pairing And Tokens

    [Fact]
    public async Task Pairs_and_stores_the_token()
    {
        var server = new FakeServer();
        var tokens = Tokens();
        using var http = server.Client();

        var paired = await ConnectorApi.Pair(http, tokens, "abcd-efgh-jklm", "Test laptop", "1.0.0", Token);

        paired.SpaceName.Should().Be("Sample space");
        (await tokens.Load(Token))!.RefreshToken.Should().Be(paired.RefreshToken);
    }

    [Fact]
    public async Task Declining_removes_the_connector_and_the_token()
    {
        var server = new FakeServer();
        var tokens = Tokens();
        using var http = server.Client();
        await ConnectorApi.Pair(http, tokens, "ABCD-EFGH-JKLM", "Test laptop", null, Token);
        using var api = new ConnectorApi(http, tokens, TimeProvider.System);

        await api.RemoveSelf(Token);

        server.RemovedSelf.Should().BeTrue();
        File.Exists(tokens.Path).Should().BeFalse();
    }

    [Fact]
    public async Task Refreshes_before_the_token_ends()
    {
        var server = new FakeServer { ExpiresIn = 600 };
        var tokens = Tokens();
        var clock = new FakeTimeProvider(DateTimeOffset.UtcNow);
        using var http = server.Client();
        await ConnectorApi.Pair(http, tokens, "ABCD-EFGH-JKLM", "Test laptop", null, Token);
        using var api = new ConnectorApi(http, tokens, clock);

        await api.SendState(State(), Token);
        clock.Advance(TimeSpan.FromMinutes(7));
        await api.SendState(State(), Token);
        server.Refreshes.Should().Be(1, "the token has three minutes left");

        clock.Advance(TimeSpan.FromMinutes(1.5));
        await api.SendState(State(), Token);
        server.Refreshes.Should().Be(2, "a token with less than two minutes left is renewed first");
    }

    [Fact]
    public async Task A_401_exits_with_the_removed_sentence()
    {
        var server = new FakeServer();
        var tokens = Tokens();
        using var http = server.Client();
        await ConnectorApi.Pair(http, tokens, "ABCD-EFGH-JKLM", "Test laptop", null, Token);
        server.Removed = true;
        using var loop = Loop(server, http, tokens, new ConnectorSettings([], [], null));

        var running = () => loop.Run(Token);

        (await running.Should().ThrowAsync<ConnectorRemovedException>()).WithMessage(ConnectorRemovedException.Sentence);
        File.Exists(tokens.Path).Should().BeFalse("a removed computer forgets its token");
    }

    [Fact]
    public void A_plain_http_origin_that_is_not_loopback_is_refused()
    {
        ConnectorHttp.Check("http://drover.example").Refusal.Should().Be(ConnectorHttp.NotSecureSentence);
        ConnectorHttp.Check("http://127.0.0.1:8080").Origin.Should().NotBeNull();
        ConnectorHttp.Check("http://localhost:8080").Origin.Should().NotBeNull();
        ConnectorHttp.Check("https://drover.example/some/path").Origin.Should().Be(new Uri("https://drover.example/"));
        ConnectorHttp.Check("ftp://drover.example").Origin.Should().BeNull();
    }

    [Fact]
    [UnsupportedOSPlatform("windows")]
    public async Task The_token_file_is_created_0600()
    {
        Assert.SkipWhen(OperatingSystem.IsWindows(), "POSIX file modes.");
        var tokens = Tokens();

        await tokens.Save(Credential(), Token);

        File.GetUnixFileMode(tokens.Path).Should().Be(UnixFileMode.UserRead | UnixFileMode.UserWrite);
    }

    [Fact]
    [UnsupportedOSPlatform("windows")]
    public async Task A_token_file_others_can_read_is_refused()
    {
        Assert.SkipWhen(OperatingSystem.IsWindows(), "POSIX file modes.");
        var tokens = Tokens();
        await tokens.Save(Credential(), Token);
        File.SetUnixFileMode(tokens.Path, UnixFileMode.UserRead | UnixFileMode.UserWrite | UnixFileMode.GroupRead | UnixFileMode.OtherRead);

        var loading = () => tokens.Load(Token);

        await loading.Should().ThrowAsync<ConnectorRefusedException>().WithMessage("*chmod 600*");
    }

    #endregion

    #region Jobs

    [Fact]
    public async Task Full_state_is_sent_on_every_start()
    {
        var (server, http, tokens) = await Paired();
        var settings = new ConnectorSettings([], [AgentCommand.Parse("claude --acp")], "1.2.3", AllowRoutines: true, AllowShared: false);

        for (var start = 0; start < 2; start++)
        {
            using var stop = CancellationTokenSource.CreateLinkedTokenSource(Token);
            using var loop = Loop(server, http, tokens, settings);
            var running = loop.Run(stop.Token);
            await Until(() => server.States.Count == start + 1);
            await stop.CancelAsync();
            await running;
        }

        server.States.Should().HaveCount(2).And.AllSatisfy(state =>
        {
            state.Folders.Should().ContainSingle(folder => folder.Name == "site");
            state.Agents.Should().Equal("claude");
            state.Version.Should().Be("1.2.3");
            state.AllowRoutines.Should().BeTrue();
            state.AllowShared.Should().BeFalse();
        });
        http.Dispose();
    }

    [Fact]
    public async Task A_job_runs_and_its_result_reaches_the_server()
    {
        var (server, http, tokens) = await Paired();
        await File.WriteAllTextAsync(Path.Combine(Site, "a.txt"), "hello", Token);

        var result = await WithLoop(server, http, tokens, new ConnectorSettings([], [], null), () =>
            server.Queue(ConnectorJobKinds.ReadFile, new LocalPathJob("a.txt")));

        result.IsError.Should().BeFalse();
        result.Result.Deserialize<LocalReadFileResult>()!.Content.Should().Be("hello");
        http.Dispose();
    }

    [Fact]
    public async Task A_dropped_claim_is_asked_again_at_once_and_only_a_second_waits()
    {
        var (server, http, tokens) = await Paired();
        await File.WriteAllTextAsync(Path.Combine(Site, "a.txt"), "hello", Token);
        var clock = new FakeTimeProvider();
        using var stop = CancellationTokenSource.CreateLinkedTokenSource(Token);
        using var loop = new ConnectorLoop(new ConnectorApi(http, tokens, TimeProvider.System), new ConnectorSettings([], [], null), Guard(), tokens, NullLogger.Instance, clock);
        server.ClaimsToDrop = 1;
        var running = loop.Run(stop.Token);

        var once = await server.Queue(ConnectorJobKinds.ReadFile, new LocalPathJob("a.txt")).WaitAsync(TimeSpan.FromSeconds(10), Token);

        once.IsError.Should().BeFalse("one dropped claim is asked again with no wait, and the clock never moved");
        server.ClaimsToDrop = 2;
        await Until(() => server.ClaimsToDrop <= 0);
        var twice = server.Queue(ConnectorJobKinds.ReadFile, new LocalPathJob("a.txt"));
        await Task.Delay(300, Token);
        twice.IsCompleted.Should().BeFalse("a second failure in a row waits before it asks again");
        clock.Advance(ConnectorLoop.RetryAfter);
        (await twice.WaitAsync(TimeSpan.FromSeconds(10), Token)).IsError.Should().BeFalse();

        await stop.CancelAsync();
        await running;
        http.Dispose();
    }

    [Fact]
    public async Task An_unattended_job_is_refused_when_the_setting_is_off_here()
    {
        var (server, http, tokens) = await Paired();

        var result = await WithLoop(server, http, tokens, new ConnectorSettings([], [], null, AllowRoutines: false, AllowShared: true), () =>
            server.Queue(ConnectorJobKinds.ListFiles, new LocalPathJob(null), unattended: true));

        result.IsError.Should().BeTrue();
        result.Result.GetProperty("error").GetString().Should().Be(ConnectorLoop.RoutinesOffSentence);
        http.Dispose();
    }

    [Fact]
    public async Task A_shared_job_is_refused_when_the_setting_is_off_here()
    {
        var (server, http, tokens) = await Paired();

        var result = await WithLoop(server, http, tokens, new ConnectorSettings([], [], null, AllowRoutines: true, AllowShared: false), () =>
            server.Queue(ConnectorJobKinds.ListFiles, new LocalPathJob(null), shared: true));

        result.IsError.Should().BeTrue();
        result.Result.GetProperty("error").GetString().Should().Be(ConnectorLoop.SharedOffSentence);
        http.Dispose();
    }

    [Fact]
    public async Task A_410_on_output_kills_the_job()
    {
        Assert.SkipWhen(OperatingSystem.IsWindows(), "POSIX shell syntax.");
        var (server, http, tokens) = await Paired();
        server.OutputGone = true;
        var marker = Path.Combine(temp.Path, "started");
        using var stop = CancellationTokenSource.CreateLinkedTokenSource(Token);
        using var loop = Loop(server, http, tokens, new ConnectorSettings([], [], null));
        var running = loop.Run(stop.Token);

        var job = server.Queue(ConnectorJobKinds.Run, new LocalRunJob($"touch {marker}; echo out; sleep 30; touch {marker}.after", null, 60));
        await Until(() => File.Exists(marker));
        await Task.Delay(500, Token);

        job.IsCompleted.Should().BeFalse("a job the server no longer has gets no result");
        File.Exists($"{marker}.after").Should().BeFalse();
        await stop.CancelAsync();
        await running.WaitAsync(TimeSpan.FromSeconds(10), Token);
        http.Dispose();
    }

    [Fact]
    public async Task Runs_at_most_eight_jobs_at_once()
    {
        Assert.SkipWhen(OperatingSystem.IsWindows(), "POSIX shell syntax.");
        var (server, http, tokens) = await Paired();
        using var stop = CancellationTokenSource.CreateLinkedTokenSource(Token);
        using var loop = Loop(server, http, tokens, new ConnectorSettings([], [], null));
        var running = loop.Run(stop.Token);

        var jobs = Enumerable.Range(0, 12).Select(_ => server.Queue(ConnectorJobKinds.Run, new LocalRunJob("sleep 1", null, 30))).ToList();
        await Task.WhenAll(jobs).WaitAsync(TimeSpan.FromSeconds(30), Token);

        server.MostAtOnce.Should().BeLessThanOrEqualTo(ConnectorLoop.MaxJobs).And.BeGreaterThan(1);
        await stop.CancelAsync();
        await running;
        http.Dispose();
    }

    [Fact]
    public async Task Two_loops_in_one_process_share_nothing()
    {
        var (first, firstHttp, firstTokens) = await Paired("one");
        var (second, secondHttp, secondTokens) = await Paired("two");
        using var stop = CancellationTokenSource.CreateLinkedTokenSource(Token);
        using var firstLoop = Loop(first, firstHttp, firstTokens, new ConnectorSettings([], [], "1"));
        using var secondLoop = Loop(second, secondHttp, secondTokens, new ConnectorSettings([], [], "2", AllowShared: true));
        var running = Task.WhenAll(firstLoop.Run(stop.Token), secondLoop.Run(stop.Token));

        var onFirst = await first.Queue(ConnectorJobKinds.ListFiles, new LocalPathJob(null), shared: true).WaitAsync(TimeSpan.FromSeconds(10), Token);
        var onSecond = await second.Queue(ConnectorJobKinds.ListFiles, new LocalPathJob(null), shared: true).WaitAsync(TimeSpan.FromSeconds(10), Token);

        onFirst.IsError.Should().BeTrue("the first loop does not allow shared conversations");
        onSecond.IsError.Should().BeFalse("the second does, and nothing of the first carries over");
        first.States.Single().Version.Should().Be("1");
        second.States.Single().Version.Should().Be("2");
        await stop.CancelAsync();
        await running;
        firstHttp.Dispose();
        secondHttp.Dispose();
    }

    #endregion

    #region Command Line

    [Fact]
    public void The_two_settings_are_off_unless_given()
    {
        var plain = CliArguments.Parse([]);
        var both = CliArguments.Parse(["--allow-routines", "--allow-shared"]);
        var pairing = CliArguments.Parse(["https://drover.example", "ABCD-EFGH-JKLM", "--folder", "/srv/site"]);

        plain.AllowRoutines.Should().BeFalse();
        plain.AllowShared.Should().BeFalse();
        both.AllowRoutines.Should().BeTrue();
        both.AllowShared.Should().BeTrue();
        pairing.Code.Should().Be("ABCD-EFGH-JKLM");
        pairing.Folders.Should().Equal("/srv/site");
        pairing.AllowRoutines.Should().BeFalse();
    }

    [Fact]
    public void An_unknown_option_is_refused()
    {
        var parsing = () => CliArguments.Parse(["--skip-tls"]);

        parsing.Should().Throw<CliUsageException>().WithMessage("*--skip-tls*");
    }

    #endregion

    #region Private Methods

    private static CancellationToken Token => TestContext.Current.CancellationToken;

    private string Site => Directory.CreateDirectory(Path.Combine(temp.Path, "site")).FullName;

    private FileTokenStore Tokens(string name = "credential") => new(Path.Combine(temp.Path, "config", $"{name}.json"));

    private FolderGuard Guard() => new([new ConnectorFolderItem("site", Site)], Path.Combine(temp.Path, "config"));

    private ConnectorStateRequest State() => new(Guard().Folders, [], null, false, false);

    private static ConnectorCredential Credential() =>
        new(FakeServer.Origin, $"refresh-{Guid.NewGuid():N}", Guid.NewGuid(), "Test laptop", "Sample person", "Sample space");

    private async Task<(FakeServer Server, HttpClient Http, FileTokenStore Tokens)> Paired(string name = "credential")
    {
        var server = new FakeServer();
        var tokens = Tokens(name);
        var http = server.Client();
        await ConnectorApi.Pair(http, tokens, "ABCD-EFGH-JKLM", "Test laptop", null, Token);
        return (server, http, tokens);
    }

    private ConnectorLoop Loop(FakeServer server, HttpClient http, FileTokenStore tokens, ConnectorSettings settings) =>
        new(new ConnectorApi(http, tokens, TimeProvider.System), settings, Guard(), tokens, NullLogger.Instance);

    private async Task<ConnectorJobResultRequest> WithLoop(
        FakeServer server,
        HttpClient http,
        FileTokenStore tokens,
        ConnectorSettings settings,
        Func<Task<ConnectorJobResultRequest>> queue)
    {
        using var stop = CancellationTokenSource.CreateLinkedTokenSource(Token);
        using var loop = Loop(server, http, tokens, settings);
        var running = loop.Run(stop.Token);
        var result = await queue().WaitAsync(TimeSpan.FromSeconds(10), Token);
        await stop.CancelAsync();
        await running;
        return result;
    }

    private static async Task Until(Func<bool> condition)
    {
        var until = DateTime.UtcNow.AddSeconds(10);

        while (!condition())
        {
            DateTime.UtcNow.Should().BeBefore(until, "the condition should hold within ten seconds");
            await Task.Delay(20, Token);
        }
    }

    #endregion
}
