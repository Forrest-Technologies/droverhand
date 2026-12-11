namespace Drover.Connector.Tests;

/// <summary>
/// <see cref="LocalJobs"/> doing real jobs in a temporary folder: real commands through the platform's shell, real
/// files. The command tests use POSIX shell syntax and run on Linux and macOS.
/// </summary>
public sealed class LocalJobsTests : IDisposable
{
    #region Private Fields

    private readonly TempFolder temp = new();

    #endregion

    #region Public Methods

    public void Dispose() => temp.Dispose();

    #endregion

    #region Commands

    [Fact]
    public async Task Run_streams_output_and_returns_the_exit_code()
    {
        Assert.SkipWhen(OperatingSystem.IsWindows(), "POSIX shell syntax.");
        var chunks = new ConcurrentQueue<(string Stream, string Text)>();

        var outcome = await Jobs().Do(ConnectorJobKinds.Run, Run("echo hi; echo oops >&2; exit 3"), Collect(chunks), TestContext.Current.CancellationToken);

        outcome.IsError.Should().BeFalse();
        var result = outcome.Result.Deserialize<LocalRunResult>()!;
        result.ExitStatus.Should().Be(3);
        result.TimedOut.Should().BeFalse();
        result.Platform.Should().Be(LocalProcess.Platform);
        string.Concat(chunks.Where(chunk => chunk.Stream == "stdout").Select(chunk => chunk.Text)).Should().Be("hi\n");
        string.Concat(chunks.Where(chunk => chunk.Stream == "stderr").Select(chunk => chunk.Text)).Should().Be("oops\n");
    }

    [Fact]
    public async Task Run_never_hands_the_command_a_secret_variable()
    {
        Assert.SkipWhen(OperatingSystem.IsWindows(), "POSIX shell syntax.");
        var mark = Guid.NewGuid().ToString("N");
        var secret = $"CHECK_{mark}_API_KEY";
        var plain = $"CHECK_{mark}_PLAIN";
        Environment.SetEnvironmentVariable(secret, "kept-here");
        Environment.SetEnvironmentVariable(plain, "seen");
        var chunks = new ConcurrentQueue<(string Stream, string Text)>();

        try
        {
            await Jobs().Do(ConnectorJobKinds.Run, Run("env"), Collect(chunks), TestContext.Current.CancellationToken);
        }
        finally
        {
            Environment.SetEnvironmentVariable(secret, null);
            Environment.SetEnvironmentVariable(plain, null);
        }

        var seen = string.Concat(chunks.Select(chunk => chunk.Text));
        seen.Should().NotContain(secret).And.NotContain("kept-here");
        seen.Should().Contain($"{plain}=seen", "only secret-named variables are held back");
    }

    [Theory]
    [InlineData("GITHUB_TOKEN", true)]
    [InlineData("aws_secret_access_key", true)]
    [InlineData("OPENAI_API_KEY", true)]
    [InlineData("PGPASSWORD", true)]
    [InlineData("DB_PASSWD", true)]
    [InlineData("GOOGLE_APPLICATION_CREDENTIALS", true)]
    [InlineData("STRIPE_APIKEY", true)]
    [InlineData("DROVER_CONNECTOR_HOME", true)]
    [InlineData("PATH", false)]
    [InlineData("HOME", false)]
    [InlineData("KEYBOARD_LAYOUT", false)]
    public void A_secret_name_is_known_by_its_shape(string name, bool secret) =>
        LocalProcess.IsSecretName(name).Should().Be(secret);

    [Fact]
    public async Task Run_runs_in_the_offered_folder()
    {
        Assert.SkipWhen(OperatingSystem.IsWindows(), "POSIX shell syntax.");
        var chunks = new ConcurrentQueue<(string Stream, string Text)>();

        await Jobs().Do(ConnectorJobKinds.Run, Run("pwd"), Collect(chunks), TestContext.Current.CancellationToken);

        string.Concat(chunks.Select(chunk => chunk.Text)).Trim().Should().Be(Site);
    }

    [Fact]
    public async Task Run_outside_an_offered_folder_is_refused()
    {
        var outside = temp.Folder("outside");

        var outcome = await Jobs().Do(ConnectorJobKinds.Run, Run("echo hi", outside), Ignore, TestContext.Current.CancellationToken);

        outcome.IsError.Should().BeTrue();
        outcome.Result.GetProperty("error").GetString().Should().Be(FolderGuard.OutsideSentence);
    }

    [Fact]
    public async Task A_timeout_kills_the_whole_process_tree()
    {
        Assert.SkipWhen(OperatingSystem.IsWindows(), "POSIX shell syntax.");
        var marker = Path.Combine(temp.Path, "grandchild.pid");

        var outcome = await Jobs().Do(
            ConnectorJobKinds.Run,
            Run($"sh -c 'echo $$ > {marker}; sleep 60'; echo never", timeoutSeconds: 1),
            Ignore,
            TestContext.Current.CancellationToken);

        outcome.Result.Deserialize<LocalRunResult>()!.TimedOut.Should().BeTrue();
        await ExpectGone(marker);
    }

    [Fact]
    public async Task Cancel_kills_the_whole_process_tree()
    {
        Assert.SkipWhen(OperatingSystem.IsWindows(), "POSIX shell syntax.");
        var marker = Path.Combine(temp.Path, "grandchild.pid");
        using var cancel = CancellationTokenSource.CreateLinkedTokenSource(TestContext.Current.CancellationToken);
        cancel.CancelAfter(TimeSpan.FromSeconds(1));

        var doing = () => Jobs().Do(ConnectorJobKinds.Run, Run($"sh -c 'echo $$ > {marker}; sleep 60'"), Ignore, cancel.Token);

        await doing.Should().ThrowAsync<OperationCanceledException>();
        await ExpectGone(marker);
    }

    [Fact]
    public async Task Stdin_is_closed()
    {
        Assert.SkipWhen(OperatingSystem.IsWindows(), "POSIX shell syntax.");
        var chunks = new ConcurrentQueue<(string Stream, string Text)>();

        var outcome = await Jobs().Do(ConnectorJobKinds.Run, Run("cat; echo done", timeoutSeconds: 10), Collect(chunks), TestContext.Current.CancellationToken);

        outcome.Result.Deserialize<LocalRunResult>()!.TimedOut.Should().BeFalse("a command that reads its input gets the end of it at once");
        string.Concat(chunks.Select(chunk => chunk.Text)).Should().Be("done\n");
    }

    #endregion

    #region Files

    [Fact]
    public async Task Read_write_and_list_work_inside_the_folder()
    {
        var write = await Jobs().Do(ConnectorJobKinds.WriteFile, Json(new LocalWriteFileJob("notes/a.txt", "hello")), Ignore, TestContext.Current.CancellationToken);
        var read = await Jobs().Do(ConnectorJobKinds.ReadFile, Json(new LocalPathJob("notes/a.txt")), Ignore, TestContext.Current.CancellationToken);
        var list = await Jobs().Do(ConnectorJobKinds.ListFiles, Json(new LocalPathJob("notes")), Ignore, TestContext.Current.CancellationToken);

        write.IsError.Should().BeFalse();
        read.Result.Deserialize<LocalReadFileResult>()!.Content.Should().Be("hello");
        list.Result.Deserialize<LocalListFilesResult>()!.Entries.Should().ContainSingle(entry => entry.Name == "a.txt" && entry.Kind == "file" && entry.Size == 5);
    }

    [Fact]
    public async Task A_file_over_the_cap_is_refused_before_it_is_read()
    {
        var big = Path.Combine(Site, "big.bin");
        await using (var stream = File.Create(big))
        {
            stream.SetLength(ConnectorLimits.MaxFileBytes + 1);
        }

        var outcome = await Jobs().Do(ConnectorJobKinds.ReadFile, Json(new LocalPathJob("big.bin")), Ignore, TestContext.Current.CancellationToken);

        outcome.IsError.Should().BeTrue();
        outcome.Result.GetProperty("error").GetString().Should().Be(LocalJobs.TooLargeSentence);
    }

    [Fact]
    public async Task A_binary_file_reports_binary()
    {
        await File.WriteAllBytesAsync(Path.Combine(Site, "image.png"), [0x89, 0x50, 0x00, 0xFF], TestContext.Current.CancellationToken);

        var outcome = await Jobs().Do(ConnectorJobKinds.ReadFile, Json(new LocalPathJob("image.png")), Ignore, TestContext.Current.CancellationToken);

        var result = outcome.Result.Deserialize<LocalReadFileResult>()!;
        result.Binary.Should().BeTrue();
        result.Content.Should().BeNull();
        result.Size.Should().Be(4);
    }

    [Fact]
    public async Task List_is_capped_at_1000()
    {
        var many = temp.Folder("site/many");

        for (var index = 0; index < ConnectorLimits.MaxListEntries + 5; index++)
        {
            await File.WriteAllTextAsync(Path.Combine(many, $"f{index:D4}"), string.Empty, TestContext.Current.CancellationToken);
        }

        var outcome = await Jobs().Do(ConnectorJobKinds.ListFiles, Json(new LocalPathJob("many")), Ignore, TestContext.Current.CancellationToken);

        var result = outcome.Result.Deserialize<LocalListFilesResult>()!;
        result.Entries.Should().HaveCount(ConnectorLimits.MaxListEntries);
        result.Truncated.Should().BeTrue();
    }

    [Fact]
    public async Task Listing_with_no_path_lists_the_offered_folders()
    {
        var outcome = await Jobs().Do(ConnectorJobKinds.ListFiles, Json(new LocalPathJob(null)), Ignore, TestContext.Current.CancellationToken);

        outcome.Result.Deserialize<LocalListFilesResult>()!.Entries.Should().ContainSingle(entry => entry.Name == Site && entry.Kind == "folder");
    }

    [Fact]
    public async Task An_unknown_kind_gets_an_error_result()
    {
        var outcome = await Jobs().Do("screenshot", Json(new { }), Ignore, TestContext.Current.CancellationToken);

        outcome.IsError.Should().BeTrue();
        outcome.Result.GetProperty("error").GetString().Should().Contain("screenshot");
    }

    #endregion

    #region Private Methods

    private string Site => Directory.CreateDirectory(Path.Combine(temp.Path, "site")).FullName;

    private LocalJobs Jobs() => new(new FolderGuard([new ConnectorFolderItem("site", Site)], Path.Combine(temp.Path, "config")));

    private static JsonElement Run(string command, string? folder = null, int timeoutSeconds = 30) =>
        Json(new LocalRunJob(command, folder, timeoutSeconds));

    private static JsonElement Json<T>(T value) => JsonSerializer.SerializeToElement(value);

    private static Func<string, string, Task> Collect(ConcurrentQueue<(string Stream, string Text)> chunks) =>
        (stream, text) =>
        {
            chunks.Enqueue((stream, text));
            return Task.CompletedTask;
        };

    private static Task Ignore(string stream, string text) => Task.CompletedTask;

    /// <summary>The process whose id the command wrote down no longer exists, within a few seconds.</summary>
    private static async Task ExpectGone(string marker)
    {
        File.Exists(marker).Should().BeTrue("the grandchild started");
        var id = int.Parse((await File.ReadAllTextAsync(marker, TestContext.Current.CancellationToken)).Trim(), System.Globalization.CultureInfo.InvariantCulture);
        var until = DateTime.UtcNow.AddSeconds(5);

        while (await IsAlive(id) && DateTime.UtcNow < until)
        {
            await Task.Delay(50, TestContext.Current.CancellationToken);
        }

        (await IsAlive(id)).Should().BeFalse("the child of the child was stopped with the command");
    }

    // Asks ps rather than reading /proc, where a process can end between finding its file and reading it. A zombie
    // has ended: only its parent has not collected it yet.
    private static async Task<bool> IsAlive(int id)
    {
        var chunks = new ConcurrentQueue<(string Stream, string Text)>();
        var asked = await LocalProcess.Run("ps", ["-o", "stat=", "-p", $"{id}"], "/", TimeSpan.FromSeconds(5), Collect(chunks), TestContext.Current.CancellationToken);
        var state = string.Concat(chunks.Where(chunk => chunk.Stream == "stdout").Select(chunk => chunk.Text)).Trim();
        return asked.ExitStatus == 0 && state.Length > 0 && !state.StartsWith('Z');
    }

    #endregion
}
