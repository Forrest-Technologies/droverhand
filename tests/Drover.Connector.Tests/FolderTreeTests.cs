namespace Drover.Connector.Tests;

/// <summary>
/// The phone's one offered folder: which paths mean a place below it, what the file jobs do there, the sentence with
/// no folder, and that the loop reports it. The folder is in memory; the companion's own implementation is checked on a
/// phone by hand. Every name and every file below is a sample.
/// </summary>
public sealed class FolderTreeTests : IDisposable
{
    #region Private Fields

    private readonly TempFolder temp = new();

    #endregion

    #region Public Methods

    public void Dispose() => temp.Dispose();

    #endregion

    #region Paths

    [Theory]
    [InlineData("notes.txt", "notes.txt")]
    [InlineData("Downloads/notes.txt", "notes.txt")]
    [InlineData("./notes.txt", "notes.txt")]
    [InlineData("trips//2026/plan.md", "trips/2026/plan.md")]
    [InlineData("Downloads/Downloads/a", "Downloads/a")]
    [InlineData("downloads/a", "downloads/a")]
    [InlineData("Downloads", "")]
    [InlineData("Downloads/", "")]
    [InlineData(".", "")]
    public void A_path_is_read_as_the_names_below_the_folder(string path, string expected) =>
        string.Join('/', FolderTreePath.Names(path, "Downloads")).Should().Be(expected);

    [Theory]
    [InlineData("..")]
    [InlineData("../secret.txt")]
    [InlineData("trips/../../secret.txt")]
    [InlineData("Downloads/../secret.txt")]
    [InlineData("a/..")]
    [InlineData("/")]
    [InlineData("/storage/emulated/0/Download/notes.txt")]
    [InlineData("/Downloads/notes.txt")]
    public void A_path_that_leaves_the_folder_or_starts_at_a_root_is_refused_as_outside(string path)
    {
        var reading = () => FolderTreePath.Names(path, "Downloads");

        reading.Should().Throw<ConnectorRefusedException>().WithMessage(FolderGuard.OutsideSentence);
    }

    [Theory]
    [InlineData("")]
    [InlineData("   ")]
    [InlineData(null)]
    public void A_missing_path_is_refused(string? path)
    {
        var reading = () => FolderTreePath.Names(path, "Downloads");

        reading.Should().Throw<ConnectorRefusedException>().WithMessage("A path is needed.");
    }

    [Theory]
    [InlineData("a\0b")]
    [InlineData("a\nb")]
    [InlineData("a/ /b")]
    public void A_path_with_a_control_character_or_a_blank_name_is_refused(string path)
    {
        var reading = () => FolderTreePath.Names(path, "Downloads");

        reading.Should().Throw<ConnectorRefusedException>().WithMessage(FolderTreePath.MalformedSentence);
    }

    [Fact]
    public void A_backslash_is_refused_and_not_read_as_a_separator()
    {
        var reading = () => FolderTreePath.Names("a\\..\\..\\b", "Downloads");

        reading.Should().Throw<ConnectorRefusedException>().WithMessage(FolderTreePath.BackslashSentence);
    }

    [Fact]
    public void A_path_longer_than_the_limit_is_refused()
    {
        var reading = () => FolderTreePath.Names(new string('a', ConnectorLimits.MaxPathCharacters + 1), "Downloads");

        reading.Should().Throw<ConnectorRefusedException>().WithMessage(FolderTreePath.MalformedSentence);
    }

    [Fact]
    public void A_result_path_reads_back_to_the_same_names()
    {
        var shown = FolderTreePath.Shown("Downloads", ["Downloads", "a.txt"]);

        shown.Should().Be("Downloads/Downloads/a.txt");
        FolderTreePath.Names(shown, "Downloads").Should().Equal("Downloads", "a.txt");
    }

    [Theory]
    [InlineData("Downloads", "Downloads")]
    [InlineData("  Trips  ", "Trips")]
    [InlineData("a/b\nc", "abc")]
    [InlineData(null, FolderTreePath.FallbackName)]
    [InlineData("", FolderTreePath.FallbackName)]
    [InlineData("..", FolderTreePath.FallbackName)]
    public void The_folders_name_is_one_the_server_takes(string? shown, string expected) =>
        FolderTreePath.RootName(shown).Should().Be(expected);

    [Fact]
    public void A_long_name_is_cut_to_what_the_server_takes() =>
        FolderTreePath.RootName(new string('n', 200)).Length.Should().Be(FolderTreePath.MaxNameCharacters);

    #endregion

    #region Jobs

    [Fact]
    public async Task A_bot_lists_the_offered_folder_and_what_is_in_it()
    {
        var tree = new MemoryFolderTree().With("b.txt", "bb").With("trips/plan.md", "x");

        var roots = (await Jobs(tree).Do(ConnectorJobKinds.ListFiles, Path(null), Ignore, Token)).Result.Deserialize<LocalListFilesResult>()!;
        var inside = (await Jobs(tree).Do(ConnectorJobKinds.ListFiles, Path("Downloads"), Ignore, Token)).Result.Deserialize<LocalListFilesResult>()!;

        roots.Entries.Should().Equal(new LocalFileEntry("Downloads", "folder", null));
        inside.Path.Should().Be("Downloads");
        inside.Entries.Select(entry => (entry.Name, entry.Kind, entry.Size)).Should().Equal(("b.txt", "file", 2L), ("trips", "folder", null));
    }

    [Fact]
    public async Task A_bot_reads_a_file_by_a_path_relative_to_the_folder_or_by_the_path_a_listing_showed()
    {
        var tree = new MemoryFolderTree().With("trips/plan.md", "go north");

        var relative = await Jobs(tree).Do(ConnectorJobKinds.ReadFile, Path("trips/plan.md"), Ignore, Token);
        var shown = await Jobs(tree).Do(ConnectorJobKinds.ReadFile, Path("Downloads/trips/plan.md"), Ignore, Token);

        foreach (var outcome in new[] { relative, shown })
        {
            outcome.IsError.Should().BeFalse();
            var result = outcome.Result.Deserialize<LocalReadFileResult>()!;
            result.Content.Should().Be("go north");
            result.Path.Should().Be("Downloads/trips/plan.md");
        }
    }

    [Fact]
    public async Task A_bot_writes_a_file_and_the_folders_above_it_and_replaces_one_that_is_there()
    {
        var tree = new MemoryFolderTree().With("old.txt", "before");

        var created = await Jobs(tree).Do(ConnectorJobKinds.WriteFile, Write("a/b/new.txt", "hello"), Ignore, Token);
        var replaced = await Jobs(tree).Do(ConnectorJobKinds.WriteFile, Write("old.txt", "after"), Ignore, Token);

        created.IsError.Should().BeFalse();
        created.Result.Deserialize<LocalWriteFileResult>()!.Should().Be(new LocalWriteFileResult("Downloads/a/b/new.txt", 5));
        replaced.IsError.Should().BeFalse();
        tree.Content("a/b/new.txt").Should().Be("hello");
        tree.Content("old.txt").Should().Be("after");
    }

    [Theory]
    [InlineData(ConnectorJobKinds.ReadFile)]
    [InlineData(ConnectorJobKinds.ListFiles)]
    [InlineData(ConnectorJobKinds.WriteFile)]
    public async Task No_job_reaches_a_place_outside_the_folder_and_the_tree_is_never_asked(string kind)
    {
        var tree = new MemoryFolderTree().With("inside.txt", "ok");
        object request = kind == ConnectorJobKinds.WriteFile ? Write("../secret.txt", "x") : Path("../secret.txt");

        var outcome = await Jobs(tree).Do(kind, Json(request), Ignore, Token);

        outcome.IsError.Should().BeTrue();
        Error(outcome).Should().Be(FolderGuard.OutsideSentence);
        tree.Asked.Should().BeEmpty("a path that leaves the folder is refused before anything is looked up");
        tree.Has("secret.txt").Should().BeFalse();
    }

    [Fact]
    public async Task A_missing_file_or_folder_and_a_folder_named_as_a_file_are_said_in_words()
    {
        var tree = new MemoryFolderTree().With("trips/plan.md", "x");

        Error(await Jobs(tree).Do(ConnectorJobKinds.ReadFile, Path("nothing.txt"), Ignore, Token)).Should().Be("There is no file at nothing.txt.");
        Error(await Jobs(tree).Do(ConnectorJobKinds.ReadFile, Path("trips"), Ignore, Token)).Should().Be("There is no file at trips.");
        Error(await Jobs(tree).Do(ConnectorJobKinds.ListFiles, Path("nothing"), Ignore, Token)).Should().Be("There is no folder at nothing.");
        Error(await Jobs(tree).Do(ConnectorJobKinds.ListFiles, Path("trips/plan.md"), Ignore, Token)).Should().Be("There is no folder at trips/plan.md.");
        Error(await Jobs(tree).Do(ConnectorJobKinds.WriteFile, Write("trips", "x"), Ignore, Token)).Should().Be("trips is a folder.");
        Error(await Jobs(tree).Do(ConnectorJobKinds.WriteFile, Write("Downloads", "x"), Ignore, Token)).Should().Be("Downloads is a folder.");
    }

    [Fact]
    public async Task A_file_in_the_way_of_a_new_folder_is_an_error_and_nothing_is_written()
    {
        var tree = new MemoryFolderTree().With("report", "a file");

        var outcome = await Jobs(tree).Do(ConnectorJobKinds.WriteFile, Write("report/part.txt", "x"), Ignore, Token);

        Error(outcome).Should().Be("report is a file, not a folder.");
        tree.Has("report/part.txt").Should().BeFalse();
    }

    [Fact]
    public async Task A_file_larger_than_a_mebibyte_is_neither_read_nor_written()
    {
        var tree = new MemoryFolderTree().With("big.bin", new string('x', ConnectorLimits.MaxFileBytes + 1));

        Error(await Jobs(tree).Do(ConnectorJobKinds.ReadFile, Path("big.bin"), Ignore, Token)).Should().Be(LocalJobs.TooLargeSentence);
        Error(await Jobs(tree).Do(ConnectorJobKinds.WriteFile, Write("huge.txt", new string('x', ConnectorLimits.MaxFileBytes + 1)), Ignore, Token))
            .Should().Be(LocalJobs.TooLargeSentence);
        tree.Has("huge.txt").Should().BeFalse();
    }

    [Fact]
    public async Task A_file_that_is_not_text_is_reported_as_binary()
    {
        var tree = new MemoryFolderTree().With("photo.bin", "a\0b");

        var result = (await Jobs(tree).Do(ConnectorJobKinds.ReadFile, Path("photo.bin"), Ignore, Token)).Result.Deserialize<LocalReadFileResult>()!;

        result.Binary.Should().BeTrue();
        result.Content.Should().BeNull();
    }

    [Theory]
    [InlineData(ConnectorJobKinds.ReadFile)]
    [InlineData(ConnectorJobKinds.ListFiles)]
    [InlineData(ConnectorJobKinds.WriteFile)]
    public async Task With_no_folder_offered_each_file_job_says_where_to_offer_one(string kind)
    {
        var tree = new MemoryFolderTree { Offered = null };
        object request = kind == ConnectorJobKinds.WriteFile ? Write("a.txt", "x") : Path("a.txt");

        var outcome = await Jobs(tree).Do(kind, Json(request), Ignore, Token);

        outcome.IsError.Should().BeTrue();
        Error(outcome).Should().Be(FolderTreeJobs.NoFolderSentence);
        Error(outcome).Should().StartWith("No folder is offered on this computer.");
        Error(outcome).Should().Contain("Companion").And.Contain(PhoneGuide.ChooseFolderWords);
        tree.Asked.Should().BeEmpty();
    }

    [Fact]
    public async Task A_phone_has_no_shell_and_no_agent_whether_or_not_a_folder_is_offered()
    {
        foreach (var offered in new[] { true, false })
        {
            var tree = new MemoryFolderTree { Offered = offered ? new ConnectorFolderItem("Downloads", "Downloads") : null };

            var run = await Jobs(tree).Do(ConnectorJobKinds.Run, Json(new LocalRunJob("ls", null, 5)), Ignore, Token);
            var agent = await Jobs(tree).Do(ConnectorJobKinds.Agent, Json(new LocalAgentJob("hi", null, null, "c", 5)), Ignore, Token);

            Error(run).Should().Be(LocalJobs.NoShellSentence);
            Error(agent).Should().Be(AcpAgents.NoAgentSentence);
        }
    }

    [Fact]
    public async Task A_provider_that_fails_is_an_error_result_and_not_a_crash()
    {
        var tree = new FailingTree();

        var outcome = await Jobs(tree).Do(ConnectorJobKinds.WriteFile, Write("a.txt", "x"), Ignore, Token);

        outcome.IsError.Should().BeTrue();
        Error(outcome).Should().Be("Android would not create a.txt.");
    }

    [Fact]
    public async Task Without_a_tree_the_jobs_are_a_computers_and_use_its_folders()
    {
        var site = temp.Folder("site");
        var guard = new FolderGuard([new ConnectorFolderItem("site", site)], null);
        temp.File("site/a.txt", "on disk");

        var outcome = await new LocalJobs(guard).Do(ConnectorJobKinds.ReadFile, Path("a.txt"), Ignore, Token);

        outcome.Result.Deserialize<LocalReadFileResult>()!.Content.Should().Be("on disk");
    }

    #endregion

    #region The Loop

    [Fact]
    public async Task The_loop_reports_the_offered_folder_and_does_a_files_job_in_it()
    {
        var server = new FakeServer();
        using var http = server.Client();
        var tokens = new FileTokenStore(System.IO.Path.Combine(temp.Path, "config", "credential.json"));
        await ConnectorApi.Pair(http, tokens, "ABCD-EFGH-JKLM", "Sample phone", null, Token);
        var tree = new MemoryFolderTree().With("a.txt", "from the phone");
        using var stop = CancellationTokenSource.CreateLinkedTokenSource(Token);
        using var loop = new ConnectorLoop(
            new ConnectorApi(http, tokens, TimeProvider.System),
            new ConnectorSettings([], [], null),
            new FolderGuard([], null),
            tokens,
            NullLogger.Instance,
            tree: tree);

        var running = loop.Run(stop.Token);
        var result = await server.Queue(ConnectorJobKinds.ReadFile, new LocalPathJob("a.txt")).WaitAsync(TimeSpan.FromSeconds(10), Token);
        await stop.CancelAsync();
        await running;

        server.States.Should().ContainSingle().Which.Folders.Should().Equal(new ConnectorFolderItem("Downloads", "Downloads"));
        result.Result.Deserialize<LocalReadFileResult>()!.Content.Should().Be("from the phone");
    }

    #endregion

    #region Private Methods

    private static CancellationToken Token => TestContext.Current.CancellationToken;

    private static LocalJobs Jobs(IFolderTree tree) => new(new FolderGuard([], null), tree: tree);

    private static Task Ignore(string stream, string text) => Task.CompletedTask;

    private static JsonElement Json(object request) => JsonSerializer.SerializeToElement(request);

    private static JsonElement Path(string? path) => Json(new LocalPathJob(path));

    private static JsonElement Write(string path, string content) => Json(new LocalWriteFileJob(path, content));

    private static string Error(LocalJobOutcome outcome) => outcome.Result.Deserialize<LocalJobError>()!.Error;

    #endregion

    #region Nested Types

    /// <summary>A tree whose system refuses to create anything, as a provider may.</summary>
    private sealed class FailingTree : IFolderTree
    {
        #region Properties

        public ConnectorFolderItem? Offered => new("Downloads", "Downloads");

        #endregion

        #region Interface Implementations

        public Task<FolderTreeEntry?> Find(IReadOnlyList<string> path, CancellationToken cancellationToken) => Task.FromResult<FolderTreeEntry?>(null);

        public Task<IReadOnlyList<LocalFileEntry>> List(IReadOnlyList<string> path, int limit, CancellationToken cancellationToken) =>
            Task.FromResult<IReadOnlyList<LocalFileEntry>>([]);

        public Task<byte[]> Read(IReadOnlyList<string> path, int limit, CancellationToken cancellationToken) => Task.FromResult<byte[]>([]);

        public Task Write(IReadOnlyList<string> path, byte[] bytes, CancellationToken cancellationToken) =>
            throw new IOException($"Android would not create {path[^1]}.");

        #endregion
    }

    #endregion
}
