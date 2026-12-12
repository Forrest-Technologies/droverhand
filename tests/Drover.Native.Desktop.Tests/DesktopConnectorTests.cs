namespace Drover.Native.Desktop.Tests;

/// <summary>
/// The desktop app as one of the person's computers, against an in-process server: the one button pairs with no code
/// shown, the token lives in secure storage only, the two switches start off and are set here, and the connector stops
/// when the app closes and starts again when it opens. This computer's screen, against a sample screen source: off by
/// default, reported only while its switch is on and the system says it can be, kept for the person who set it, with
/// Pause, the question for an app and the apps always allowed. The people, spaces, folders, bots and apps are samples.
/// </summary>
public sealed class DesktopConnectorTests : IDisposable
{
    #region Private Fields

    private static readonly Guid personId = Guid.Parse("0196f1a0-0000-7000-8000-0000000000d1");

    private static readonly Guid spaceId = Guid.Parse("0196f1a0-0000-7000-8000-0000000000d2");

    private static readonly Uri origin = new("http://127.0.0.1:5998");

    private static readonly ScreenCaller caller = new(Guid.Parse("0196f1a0-0000-7000-8000-0000000000d3"), "Sample laptop", "Sample person");

    private static readonly string run = new('a', 32);

    private static readonly string conversation = new('c', 32);

    private readonly ServerFake server = new();

    private readonly MemoryStorage storage = new();

    private readonly DirectoryInfo folder = Directory.CreateTempSubdirectory("drover-desktop-connector-");

    private readonly List<DesktopConnector> made = [];

    private readonly SampleScreenSource source = new();

    #endregion

    #region Properties

    private string AppsFile => Path.Combine(folder.FullName, "kept", "allowed-apps.json");

    /// <summary>The folder as the connector keeps it: links resolved, as on macOS where the temporary folder is under a link.</summary>
    private string KeptFolder => new FolderGuard([new ConnectorFolderItem(folder.Name, folder.FullName)], null).Folders[0].Path;

    #endregion

    #region Public Methods

    [Fact]
    public async Task The_button_pairs_with_no_code_shown()
    {
        var connector = Make();
        var told = 0;
        connector.Changed += () => told++;

        await connector.AddFolder(spaceId);
        await server.Claiming.Task.WaitAsync(TimeSpan.FromSeconds(10), TestContext.Current.CancellationToken);

        server.Requests.Should().ContainInOrder($"POST /api/spaces/{spaceId}/connectors/pairing", "POST /api/connector/pair");
        server.PairedWith.Should().Be(server.Code, "the code the server gave is handed straight to the connector");
        var state = connector.State(spaceId);
        state.Should().BeEquivalentTo(new ThisComputerState(true, server.ConnectorId, [KeptFolder], false, false));
        JsonSerializer.Serialize(state).Should().NotContain(server.Code, "no code reaches the screen");
        told.Should().BePositive();
        server.States.Should().ContainSingle().Which.Folders.Should().ContainSingle().Which.Path.Should().Be(KeptFolder);
    }

    [Fact]
    public async Task The_token_is_kept_in_secure_storage_and_no_file_is_written()
    {
        var since = DateTime.UtcNow.AddSeconds(-1);
        var connector = Make();

        await connector.AddFolder(spaceId);
        await server.Claiming.Task.WaitAsync(TimeSpan.FromSeconds(10), TestContext.Current.CancellationToken);

        var kept = storage.Values.Values.Where(value => value.Contains(server.RefreshToken, StringComparison.Ordinal)).ToList();
        kept.Should().ContainSingle("the token after the last refresh is kept under one key of the secure storage");
        WrittenSince(since).Where(file => Holds(file, server.RefreshToken) || Holds(file, server.FirstRefreshToken))
            .Should().BeEmpty("the token never reaches a file");
    }

    [Fact]
    public async Task The_two_settings_are_off_by_default_and_set_only_on_this_computer()
    {
        var connector = Make();

        await connector.AddFolder(spaceId);
        await server.Claiming.Task.WaitAsync(TimeSpan.FromSeconds(10), TestContext.Current.CancellationToken);
        var spacesRequests = server.Requests.Count(request => request.Contains("/api/spaces/", StringComparison.Ordinal));
        server.States.Should().ContainSingle().Which.Should().Match<ConnectorStateRequest>(state => !state.AllowRoutines && !state.AllowShared);

        server.Claiming = new(TaskCreationOptions.RunContinuationsAsynchronously);
        await connector.SetAllowRoutines(spaceId, true);
        await server.Claiming.Task.WaitAsync(TimeSpan.FromSeconds(10), TestContext.Current.CancellationToken);

        connector.State(spaceId).Should().Match<ThisComputerState>(state => state.AllowRoutines && !state.AllowShared);
        server.States.Last().Should().Match<ConnectorStateRequest>(state => state.AllowRoutines && !state.AllowShared);
        storage.Values[$"drover.connector.{spaceId:N}"].Should().Contain("\"allowRoutines\":true").And.Contain("\"allowShared\":false");
        server.Requests.Count(request => request.Contains("/api/spaces/", StringComparison.Ordinal))
            .Should().Be(spacesRequests, "a switch is set on this computer and tells the server only through the connector's own state");
    }

    [Fact]
    public async Task The_loop_stops_when_the_app_closes()
    {
        var connector = Make();
        await connector.AddFolder(spaceId);
        await server.Claiming.Task.WaitAsync(TimeSpan.FromSeconds(10), TestContext.Current.CancellationToken);
        connector.Running.Should().Equal(spaceId);

        connector.Dispose();

        connector.Running.Should().BeEmpty("closing the app waits for the connector to stop");
        server.ClaimsCancelled.Should().BePositive("the waiting claim ends with the app");
        var after = server.Requests.Count;
        await Task.Delay(TimeSpan.FromMilliseconds(300), TestContext.Current.CancellationToken);
        server.Requests.Count.Should().Be(after, "nothing is asked of the server once the app has closed");

        server.Claiming = new(TaskCreationOptions.RunContinuationsAsynchronously);
        var reopened = Make();
        await reopened.Resume();
        await server.Claiming.Task.WaitAsync(TimeSpan.FromSeconds(10), TestContext.Current.CancellationToken);
        reopened.Running.Should().Equal([spaceId], "the app starts the connector again when it opens, with no button and no code");
        server.Requests.Count(request => request.EndsWith("/pairing", StringComparison.Ordinal)).Should().Be(1);
    }

    [Fact]
    public void Non_desktop_targets_do_not_reference_the_connector()
    {
        var root = RepositoryRoot();
        var project = XDocument.Load(Path.Combine(root, "src", "Drover.Native", "Drover.Native.csproj"));

        var references = project.Descendants("ProjectReference")
            .Where(reference => reference.Attribute("Include")?.Value.Contains("Drover.Connector", StringComparison.Ordinal) is true)
            .ToList();
        references.Should().ContainSingle();
        references[0].Parent!.Attribute("Condition")?.Value.Should()
            .Be("$([MSBuild]::GetTargetPlatformIdentifier('$(TargetFramework)')) == 'desktop'", "Android, iOS and browser builds carry none of it");

        var native = Path.Combine(root, "src", "Drover.Native");
        var desktopOnly = $"{Path.Combine(native, "Platforms", "Desktop")}{Path.DirectorySeparatorChar}";
        Directory.EnumerateFiles(native, "*.cs", SearchOption.AllDirectories)
            .Where(file => !file.Contains($"{Path.DirectorySeparatorChar}obj{Path.DirectorySeparatorChar}", StringComparison.Ordinal)
                && !file.Contains($"{Path.DirectorySeparatorChar}bin{Path.DirectorySeparatorChar}", StringComparison.Ordinal))
            .Where(file => File.ReadAllText(file).Contains("Drover.Connector", StringComparison.Ordinal)
                || File.ReadAllText(file).Contains("ConnectorLoop", StringComparison.Ordinal))
            .Should().OnlyContain(file => file.StartsWith(desktopOnly, StringComparison.Ordinal), "only the desktop folder uses the connector");
    }

    [Fact]
    public async Task The_screen_is_off_by_default_and_no_connector_reports_one()
    {
        var connector = await Paired(source);

        connector.Screen.Should().BeEquivalentTo(new ThisScreenState(
            ScreenReadiness.Ready,
            false,
            false,
            [],
            Asking: [],
            Freedoms: [],
            Checks:
            [
                new(ScreenCheckKind.WindowsSession, ScreenFinding.Passed),
                new(ScreenCheckKind.DriverFolder, ScreenFinding.Passed),
                new(ScreenCheckKind.Driver, ScreenFinding.NotCheckedYet),
            ],
            System: LocalProcess.Platform));
        server.States.Should().ContainSingle().Which.Screen.Should().BeNull();
        source.Started.Should().BeEmpty("nothing about the screen starts until its person turns it on");
    }

    [Fact]
    public async Task Turning_it_on_reports_the_screen_and_turning_it_off_reports_none_and_lets_it_go()
    {
        var connector = await Paired(source);
        var told = 0;
        connector.Changed += () => told++;

        await Restarted(() => connector.SetAllowScreen(true));

        connector.Screen.Allowed.Should().BeTrue();
        server.States.Last().Screen.Should().Be(new ConnectorScreenItem(1920, 1080, LocalProcess.Platform));
        source.Started.Should().ContainSingle();
        storage.Values[DesktopScreen.SettingsKey].Should().Contain("\"allowed\":true").And.Contain("\"takeOver\":false");
        told.Should().BePositive();
        var spacesRequests = server.Requests.Count(request => request.Contains("/api/spaces/", StringComparison.Ordinal));

        await Restarted(() => connector.SetAllowScreen(false));

        connector.Screen.Allowed.Should().BeFalse();
        server.States.Last().Screen.Should().BeNull("a state with no screen is what makes the server delete its screen approvals");
        source.Started[0].Disposed.Should().BeTrue("turning it off stops the screen");
        storage.Values[DesktopScreen.SettingsKey].Should().Contain("\"allowed\":false");
        server.States.Last().Folders.Should().ContainSingle("the folders stay offered");
        server.Requests.Count(request => request.Contains("/api/spaces/", StringComparison.Ordinal))
            .Should().Be(spacesRequests, "the switch tells the server only through the connector's own state");
    }

    [Fact]
    public async Task The_switch_is_kept_for_the_person_who_set_it()
    {
        var connector = await Paired(source);
        await Restarted(() => connector.SetAllowScreen(true));
        await connector.SetTakeOver(true);
        connector.Dispose();

        var reopenedSource = new SampleScreenSource();
        server.Claiming = new(TaskCreationOptions.RunContinuationsAsynchronously);
        var reopened = Make(reopenedSource);
        await reopened.Resume();
        await server.Claiming.Task.WaitAsync(TimeSpan.FromSeconds(10), TestContext.Current.CancellationToken);

        reopened.Screen.Should().Match<ThisScreenState>(state => state.Allowed && state.TakeOver);
        server.States.Last().Screen.Should().NotBeNull("the screen is offered again when the app opens, with no switch touched");
        reopened.Dispose();

        var othersSource = new SampleScreenSource();
        var other = Make(othersSource, Guid.Parse("0196f1a0-0000-7000-8000-0000000000d9"));
        await other.Resume();

        other.Screen.Should().Match<ThisScreenState>(state => !state.Allowed && !state.TakeOver, "what one person turned on is not another's to inherit");
        othersSource.Started.Should().BeEmpty();
    }

    [Fact]
    public async Task A_build_with_no_screen_shows_none_and_its_switch_cannot_be_turned_on()
    {
        source.Readiness = ScreenReadiness.NotInThisBuild;
        var connector = await Paired(source);
        var states = server.States.Count;

        await connector.SetAllowScreen(true);

        connector.Screen.Should().BeEquivalentTo(ThisScreenState.None with { Asking = [], Freedoms = [], Checks = [], System = LocalProcess.Platform });
        storage.Values[DesktopScreen.SettingsKey].Should().Contain("\"allowed\":false");
        server.States.Should().HaveCount(states, "nothing changed, so no connector started again");
        server.States.Should().OnlyContain(state => state.Screen == null);
    }

    [Theory]
    [InlineData(ScreenReadiness.UnsignedBuild)]
    [InlineData(ScreenReadiness.DesktopNotSupported)]
    [InlineData(ScreenReadiness.NoDesktopSession)]
    [InlineData(ScreenReadiness.ProtectedFolder)]
    public async Task Where_the_screen_can_never_be_offered_the_switch_stays_off(ScreenReadiness readiness)
    {
        source.Readiness = readiness;
        var connector = await Paired(source);

        await connector.SetAllowScreen(true);

        connector.Screen.Should().Match<ThisScreenState>(state => state.Readiness == readiness && !state.Allowed);
        source.Started.Should().BeEmpty();
        server.States.Should().OnlyContain(state => state.Screen == null);
    }

    [Theory]
    [InlineData(ScreenReadiness.MissingPermission)]
    [InlineData(ScreenReadiness.RestartNeeded)]
    public async Task On_with_something_missing_reports_no_screen_until_the_system_allows_it(ScreenReadiness missing)
    {
        source.Readiness = missing;
        var connector = await Paired(source);

        await connector.SetAllowScreen(true);

        connector.Screen.Should().Match<ThisScreenState>(state => state.Readiness == missing && state.Allowed, "the person's wish is kept");
        source.Started.Should().BeEmpty();
        server.States.Should().OnlyContain(state => state.Screen == null);

        source.Readiness = ScreenReadiness.Ready;
        await Restarted(connector.CheckScreen);

        connector.Screen.Readiness.Should().Be(ScreenReadiness.Ready);
        server.States.Last().Screen.Should().NotBeNull("the card is opened again after the person allowed it, and the screen is offered");
    }

    [Fact]
    public async Task A_screen_that_does_not_start_says_so_and_reports_none()
    {
        source.FailsToStart = true;
        var connector = await Paired(source);

        await connector.SetAllowScreen(true);

        connector.Screen.Problem.Should().Be(DesktopScreen.StartFailedSentence);
        connector.Screen.Problem.Should().NotContain("sample driver", "what the driver said is never shown");
        server.States.Should().OnlyContain(state => state.Screen == null);

        source.FailsToStart = false;
        await connector.SetAllowScreen(false);
        await Restarted(() => connector.SetAllowScreen(true));

        connector.Screen.Problem.Should().BeNull();
        server.States.Last().Screen.Should().NotBeNull();
    }

    [Fact]
    public async Task A_driver_that_is_not_the_pinned_file_says_so_in_its_own_sentence()
    {
        source.Refuses = DriverStore.WrongFileSentence;
        var connector = await Paired(source);

        await connector.SetAllowScreen(true);

        connector.Screen.Should().Match<ThisScreenState>(state => state.Problem == DriverStore.WrongFileSentence && !state.Starting);
        source.Started.Should().BeEmpty();
        server.States.Should().OnlyContain(state => state.Screen == null);
    }

    [Fact]
    public async Task What_the_person_lets_bots_do_under_advanced_starts_off_reaches_the_screen_jobs_and_is_kept_for_them_only()
    {
        var connector = await Paired(source);
        await Restarted(() => connector.SetAllowScreen(true));
        var states = server.States.Count;

        connector.Screen.Freedoms.Should().BeEmpty("every safeguard is on until the person turns one off");

        await connector.SetScreenFreedom(ScreenFreedom.EveryApp, true);
        await connector.SetScreenFreedom(ScreenFreedom.AnyText, true);
        await connector.SetScreenFreedom(ScreenFreedom.AnyText, true);
        await connector.SetScreenFreedom(ScreenFreedom.AnyKeys, true);
        await connector.SetScreenFreedom(ScreenFreedom.AnyKeys, false);

        connector.Screen.Freedoms.Should().Equal(ScreenFreedom.EveryApp, ScreenFreedom.AnyText);
        storage.Values[DesktopScreen.SettingsKey].Should().Contain("\"freedoms\":[\"EveryApp\",\"AnyText\"]");
        server.States.Should().HaveCount(states, "the server is told nothing of them, and no connector starts again");

        var reopened = Make(source);
        await reopened.Resume();
        reopened.Screen.Freedoms.Should().Equal([ScreenFreedom.EveryApp, ScreenFreedom.AnyText], "they are kept for the person who set them");

        var kept = storage.Values[DesktopScreen.SettingsKey];
        storage.Values[DesktopScreen.SettingsKey] = kept.Replace("\"AnyText\"", "\"SampleUnknown\"", StringComparison.Ordinal);
        var newer = Make(source);
        await newer.Resume();
        newer.Screen.Freedoms.Should().Equal([ScreenFreedom.EveryApp], "a word this build does not know loosens nothing");

        var other = Make(new SampleScreenSource(), Guid.Parse("0196f1a0-0000-7000-8000-0000000000d9"));
        await other.Resume();
        other.Screen.Freedoms.Should().BeEmpty("what one person loosened is not another's to inherit");
    }

    [Fact]
    public async Task The_screen_jobs_are_handed_the_persons_choices_when_they_start_and_when_one_changes()
    {
        using var screen = NewScreen(source);
        await screen.Open(personId);
        await screen.SetFreedom(ScreenFreedom.GuardedApps, true);
        await screen.SetAllowed(true);
        var jobs = screen.Jobs!;

        jobs.Choices.Should().Be(ScreenChoices.Safe with { RefuseApps = false }, "a choice made before the screen started still counts");

        await screen.SetFreedom(ScreenFreedom.EveryApp, true);
        await screen.SetFreedom(ScreenFreedom.AnyKeys, true);
        await screen.SetFreedom(ScreenFreedom.AnyText, true);
        jobs.Choices.Should().Be(new ScreenChoices(AskForEachApp: false, RefuseApps: false, RefuseKeys: false, RefuseText: false));

        await jobs.Do(ConnectorJobKinds.ScreenWindows, Job(new LocalScreenJob(run, conversation, "Sample bot")), caller, TestContext.Current.CancellationToken);
        await Click(jobs);
        screen.State.Asking.Should().BeEmpty("with every app always allowed, no question is shown");
        source.Started[^1].Clicks.Should().Be(1);

        foreach (var freedom in Enum.GetValues<ScreenFreedom>())
        {
            await screen.SetFreedom(freedom, false);
        }

        jobs.Choices.Should().Be(ScreenChoices.Safe);
        var waiting = Click(jobs);
        var question = await Question(screen);
        waiting.IsCompleted.Should().BeFalse("the action waits for the person's answer");
        screen.Answer(question.Id, ScreenAppChoice.DontAllow);
        Note(await waiting).Should().Be(
            "Sample person did not allow Sample mail in this conversation.",
            "turned back, the app asks and keeps nothing as always allowed");
    }

    [Fact]
    public async Task The_stop_key_is_held_only_while_a_bot_holds_the_screen_and_it_is_not_paused()
    {
        using var screen = NewScreen(source);
        await screen.Open(personId);
        await screen.SetAllowed(true);
        var jobs = screen.Jobs!;

        source.Held.Should().NotContain(true, "no bot has the screen yet, so Esc is everyone's key");

        await jobs.Do(ConnectorJobKinds.ScreenWindows, Job(new LocalScreenJob(run, conversation, "Sample bot")), caller, TestContext.Current.CancellationToken);
        source.Held[^1].Should().BeTrue("a bot holds the screen");

        screen.Pause();
        source.Held[^1].Should().BeFalse("a paused screen takes nothing from the keyboard");

        screen.Resume();
        await screen.SetAllowed(false);
        source.Held[^1].Should().BeFalse();
    }

    [Fact]
    public async Task One_screen_serves_every_space_and_asks_its_person_about_an_app_once()
    {
        using var screen = NewScreen(source);
        var told = 0;
        screen.Changed += () => Interlocked.Increment(ref told);
        screen.Jobs.Should().BeNull();
        await screen.Open(personId);
        await screen.SetAllowed(true);
        var jobs = screen.Jobs!;
        screen.Jobs.Should().BeSameAs(jobs, "every space's connector is handed the same screen jobs");

        await jobs.Do(ConnectorJobKinds.ScreenWindows, Job(new LocalScreenJob(run, conversation, "Sample bot")), caller, TestContext.Current.CancellationToken);
        screen.State.Should().Match<ThisScreenState>(state => state.InUse && state.Bot == "Sample bot" && state.App == null);

        var first = Click(jobs);
        var request = await Question(screen);
        var second = Click(jobs);
        first.IsCompleted.Should().BeFalse("the first action waits for the person's answer");
        second.IsCompleted.Should().BeFalse("another action waits its turn behind the first");
        screen.State.Asking.Should().ContainSingle("only the action holding the turn opens a question");
        request.Should().BeEquivalentTo(new { Bot = "Sample bot", App = SampleScreen.App });
        source.Started[0].Clicks.Should().Be(0);

        // Closed without an answer: nothing is allowed, and the app asks again.
        screen.Answer(request.Id, null);
        Note(await first).Should().Be("Sample bot needs your yes to use Sample mail.");
        var askedAgain = await Question(screen);
        second.IsCompleted.Should().BeFalse("the queued action waits for its new question");
        source.Started[0].Clicks.Should().Be(0);

        screen.Answer(askedAgain.Id, ScreenAppChoice.AlwaysAllow);
        (await second).Result.GetProperty("done").GetBoolean().Should().BeTrue(
            "the waiting action carries on as soon as the person allows it");
        screen.State.Apps.Should().Equal(new AllowedScreenApp(SampleScreen.AppId, SampleScreen.App));
        (await File.ReadAllTextAsync(AppsFile, TestContext.Current.CancellationToken)).Should().Contain(SampleScreen.AppId, "always allow is kept on this computer");

        screen.State.Should().Match<ThisScreenState>(state => state.InUse && state.Bot == "Sample bot" && state.App == SampleScreen.App && state.Asking!.Count == 0);
        told.Should().BePositive();

        screen.RemoveApp(SampleScreen.AppId);
        screen.State.Apps.Should().BeEmpty();
        var afterRemoval = Click(jobs);
        var afterRemovalQuestion = await Question(screen);
        afterRemoval.IsCompleted.Should().BeFalse("a removed app asks again");
        screen.Answer(afterRemovalQuestion.Id, ScreenAppChoice.DontAllow);
        Note(await afterRemoval).Should().Be("Sample person did not allow Sample mail in this conversation.");
        Note(await Click(jobs)).Should().Be(
            "Sample person did not allow Sample mail in this conversation.",
            "a refusal holds for the rest of the conversation");
        screen.State.Asking.Should().BeEmpty("a refused app does not ask again in its conversation");
    }

    [Fact]
    public async Task Pause_stops_the_bot_until_resume_and_the_stop_key_pauses_too()
    {
        using var screen = NewScreen(source);
        await screen.Open(personId);
        await screen.SetAllowed(true);
        var jobs = screen.Jobs!;
        await jobs.Do(ConnectorJobKinds.ScreenWindows, Job(new LocalScreenJob(run, conversation, "Sample bot")), caller, TestContext.Current.CancellationToken);

        screen.Pause();

        screen.State.Paused.Should().BeTrue();
        Note(await Click(jobs)).Should().Be(ScreenJobs.TakenBackSentence);
        Note(await Click(jobs)).Should().Be("Sample person paused the screen of Sample laptop.");

        screen.Resume();
        screen.State.Paused.Should().BeFalse();

        source.Stop!();
        screen.State.Paused.Should().BeTrue("the stop key the source registers is the same Pause");
    }

    [Fact]
    public async Task Take_over_is_handed_to_the_screen_jobs_and_turning_the_screen_off_takes_the_question_with_it()
    {
        using var screen = NewScreen(source);
        await screen.Open(personId);
        await screen.SetTakeOver(true);
        await screen.SetAllowed(true);
        var jobs = screen.Jobs!;

        jobs.TakeOver.Should().BeTrue("a switch set before the screen started still counts");
        await screen.SetTakeOver(false);
        jobs.TakeOver.Should().BeFalse();
        storage.Values[DesktopScreen.SettingsKey].Should().Contain("\"takeOver\":false");

        await jobs.Do(ConnectorJobKinds.ScreenWindows, Job(new LocalScreenJob(run, conversation, "Sample bot")), caller, TestContext.Current.CancellationToken);
        var waiting = Click(jobs);
        await Question(screen);
        waiting.IsCompleted.Should().BeFalse("the action waits while its question is visible");
        var reconnected = 0;
        screen.Reconnect = () =>
        {
            reconnected++;
            screen.Jobs.Should().BeNull("the connectors start again without the screen before it is let go");
            source.Started[0].Disposed.Should().BeFalse();
            return Task.CompletedTask;
        };

        await screen.SetAllowed(false);

        (await waiting).IsError.Should().BeTrue("turning the screen off cancels the waiting action");
        reconnected.Should().Be(1);
        screen.Jobs.Should().BeNull();
        source.Started[0].Disposed.Should().BeTrue();
        screen.State.Should().Match<ThisScreenState>(state => !state.InUse && !state.Paused && state.Asking!.Count == 0);
    }

    public void Dispose()
    {
        foreach (var connector in made)
        {
            connector.Dispose();
        }

        server.Dispose();
        folder.Delete(recursive: true);
    }

    #endregion

    #region Private Methods

    private DesktopConnector Make(IScreenSource? screenSource = null, Guid? signedIn = null)
    {
        // The in-process server stands in for the network: a client over it is the only way to reach it.
#pragma warning disable RS0030
        var api = new DroverApi(new HttpClient(server, disposeHandler: false) { BaseAddress = origin });
#pragma warning restore RS0030
        var session = new SessionState(api, new ShareInbox());
        session.Begin(new SessionResponse(signedIn ?? personId, "sample@example.test", "Sample person", [new SpaceSummary(spaceId, "personal", "Sample space", "sample", "owner")]));
        var connector = new DesktopConnector(
            api,
            session,
            storage,
            () => Task.FromResult<string?>(folder.FullName),
            Connect,
            NullLogger<DesktopConnector>.Instance,
            "1.0.0",
            screenSource is null ? null : NewScreen(screenSource));
        made.Add(connector);
        return connector;
    }

    private DesktopScreen NewScreen(IScreenSource screenSource) =>
        new(screenSource, storage, AppsFile, NullLogger<DesktopScreen>.Instance);

    /// <summary>Pairs this computer, and waits until its connector asks the server for work.</summary>
    private async Task<DesktopConnector> Paired(IScreenSource screenSource)
    {
        var connector = Make(screenSource);
        await connector.AddFolder(spaceId);
        await server.Claiming.Task.WaitAsync(TimeSpan.FromSeconds(10), TestContext.Current.CancellationToken);
        return connector;
    }

    /// <summary>Does what the person did, and waits until the connector that started again asks the server for work.</summary>
    private async Task Restarted(Func<Task> change)
    {
        server.Claiming = new(TaskCreationOptions.RunContinuationsAsynchronously);
        await change();
        await server.Claiming.Task.WaitAsync(TimeSpan.FromSeconds(10), TestContext.Current.CancellationToken);
    }

    private static JsonElement Job<T>(T request) => JsonSerializer.SerializeToElement(request);

    private static Task<LocalJobOutcome> Click(ScreenJobs jobs) =>
        jobs.Do(
            ConnectorJobKinds.ScreenClick,
            Job(new LocalScreenClickJob(run, conversation, SampleScreen.Window, "e1", null, null, "left", false, "Sample bot")),
            caller,
            TestContext.Current.CancellationToken);

    /// <summary>Waits for the screen's next app question without polling.</summary>
    private static async Task<ScreenAppRequest> Question(DesktopScreen screen)
    {
        var shown = new TaskCompletionSource<ScreenAppRequest>(TaskCreationOptions.RunContinuationsAsynchronously);

        void CaptureQuestion()
        {
            if (screen.State.Asking is [var question, ..])
            {
                shown.TrySetResult(question);
            }
        }

        screen.Changed += CaptureQuestion;

        try
        {
            CaptureQuestion();
            return await shown.Task.WaitAsync(TimeSpan.FromSeconds(10), TestContext.Current.CancellationToken);
        }
        finally
        {
            screen.Changed -= CaptureQuestion;
        }
    }

    private static string? Note(LocalJobOutcome outcome) =>
        outcome.Result.TryGetProperty("note", out var note) ? note.GetString() : null;

    private static Task Until(Func<bool> holds) => Until(() => Task.FromResult(holds()));

    /// <summary>Waits for what the screen jobs keep on their own thread after an answer.</summary>
    private static async Task Until(Func<Task<bool>> holds)
    {
        for (var attempt = 0; attempt < 500; attempt++)
        {
            if (await holds())
            {
                return;
            }

            await Task.Delay(TimeSpan.FromMilliseconds(10), TestContext.Current.CancellationToken);
        }

        Assert.Fail("What was waited for did not happen.");
    }

    private HttpClient Connect(Uri address)
    {
#pragma warning disable RS0030 // The in-process server stands in for the network.
        return new HttpClient(server, disposeHandler: false) { BaseAddress = address, Timeout = Timeout.InfiniteTimeSpan };
#pragma warning restore RS0030
    }

    // Where a program keeps its files: the files at the top of each place, and everything in any folder there named
    // after Drover, as the command line connector's own settings folder is.
    private IEnumerable<string> WrittenSince(DateTime since)
    {
        string[] places =
        [
            Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData),
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            Environment.GetFolderPath(Environment.SpecialFolder.UserProfile),
            Path.GetTempPath(),
            folder.FullName,
            Directory.GetCurrentDirectory(),
        ];

        var flat = new EnumerationOptions { IgnoreInaccessible = true };
        var deep = new EnumerationOptions { RecurseSubdirectories = true, IgnoreInaccessible = true, AttributesToSkip = FileAttributes.ReparsePoint };
        var existing = places.Where(place => place.Length > 0 && Directory.Exists(place)).ToList();
        var droverFolders = existing
            .SelectMany(place => Directory.EnumerateDirectories(place, "*", flat))
            .Where(directory => Path.GetFileName(directory).Contains("drover", StringComparison.OrdinalIgnoreCase)
                && !directory.StartsWith(folder.FullName, StringComparison.Ordinal));

        // A pipe or a socket shows no length, and reading one would wait for ever; a token is never empty.
        return existing.SelectMany(place => Directory.EnumerateFiles(place, "*", flat))
            .Concat(droverFolders.SelectMany(directory => FilesBeneath(directory, deep)))
            .Where(file => File.GetLastWriteTimeUtc(file) >= since && new FileInfo(file) is { Exists: true, Length: > 0 and < 1024 * 1024 });
    }

    /// <summary>
    /// Every file beneath a folder. Other tests keep folders of the app's name in the temporary folder and remove
    /// them when they end; one that goes while it is being read holds nothing this test wrote.
    /// </summary>
    private static List<string> FilesBeneath(string directory, EnumerationOptions deep)
    {
        try
        {
            return [.. Directory.EnumerateFiles(directory, "*", deep)];
        }
        catch (DirectoryNotFoundException gone)
        {
            // A folder that is gone holds no file.
            return gone is null ? [directory] : [];
        }
    }

    private static bool Holds(string file, string? text)
    {
        if (text is null)
        {
            return false;
        }

        try
        {
            return File.ReadAllText(file).Contains(text, StringComparison.Ordinal);
        }
        catch (Exception unreadable) when (unreadable is IOException or UnauthorizedAccessException)
        {
            // A file another program holds open cannot hold what this test wrote.
            return unreadable is null;
        }
    }

    private static string RepositoryRoot()
    {
        var directory = new DirectoryInfo(AppContext.BaseDirectory);
        while (directory is not null && !File.Exists(Path.Combine(directory.FullName, "Drover.slnx")))
        {
            directory = directory.Parent;
        }

        return directory?.FullName ?? throw new InvalidOperationException("The repository root was not found.");
    }

    #endregion

    #region Nested Types

    /// <summary>The app's secure storage, in memory.</summary>
    private sealed class MemoryStorage : ISecureStorage
    {
        #region Properties

        public ConcurrentDictionary<string, string> Values { get; } = new();

        #endregion

        #region Interface Implementations

#pragma warning disable DRV0001 // The storage API's own names.
        public Task<string?> GetAsync(string key) => Task.FromResult(Values.GetValueOrDefault(key));

        public Task SetAsync(string key, string value)
        {
            Values[key] = value;
            return Task.CompletedTask;
        }
#pragma warning restore DRV0001

        public bool Remove(string key) => Values.TryRemove(key, out _);

        #endregion
    }

    /// <summary>
    /// The server as the app and its connector see it: one pairing code, the pair and refresh routes with tokens the
    /// test makes, the connector's state, and a claim that waits until the connector stops.
    /// </summary>
    private sealed class ServerFake : HttpMessageHandler
    {
        #region Private Fields

        private int claimsCancelled;

        #endregion

        #region Properties

        public string Code { get; } = $"{RandomNumberGenerator.GetHexString(4)}-{RandomNumberGenerator.GetHexString(4)}-{RandomNumberGenerator.GetHexString(4)}";

        public Guid ConnectorId { get; } = Guid.NewGuid();

        public string? PairedWith { get; private set; }

        public string? FirstRefreshToken { get; private set; }

        public string RefreshToken { get; private set; } = string.Empty;

        public ConcurrentQueue<string> Requests { get; } = new();

        public ConcurrentQueue<ConnectorStateRequest> States { get; } = new();

        public TaskCompletionSource Claiming { get; set; } = new(TaskCreationOptions.RunContinuationsAsynchronously);

        public int ClaimsCancelled => claimsCancelled;

        #endregion

        #region Overrides

        protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
        {
            var path = request.RequestUri!.AbsolutePath;
            Requests.Enqueue($"{request.Method} {path}");

            switch (request.Method.Method, path)
            {
                case ("POST", var pairing) when pairing.EndsWith("/connectors/pairing", StringComparison.Ordinal):
                    return Ok(new ConnectorPairingResponse(ConnectorId, Code, DateTimeOffset.UtcNow.AddMinutes(10)));
                case ("POST", "/api/connector/pair"):
                    PairedWith = (await request.Content!.ReadFromJsonAsync<JsonElement>(cancellationToken)).GetProperty("code").GetString();
                    FirstRefreshToken = NewToken();
                    RefreshToken = FirstRefreshToken;
                    return Ok(new
                    {
                        accessToken = NewToken(),
                        expiresIn = 600,
                        refreshToken = RefreshToken,
                        connectorId = ConnectorId,
                        connectorName = "Sample laptop",
                        accountName = "Sample person",
                        spaceName = "Sample space",
                    });
                case ("POST", "/api/connector/refresh"):
                    RefreshToken = NewToken();
                    return Ok(new { accessToken = NewToken(), expiresIn = 600, refreshToken = RefreshToken });
                case ("PUT", "/api/connector/state"):
                    States.Enqueue((await request.Content!.ReadFromJsonAsync<ConnectorStateRequest>(JsonSerializerOptions.Web, cancellationToken))!);
                    return new HttpResponseMessage(HttpStatusCode.NoContent);
                case ("DELETE", "/api/connector"):
                    return new HttpResponseMessage(HttpStatusCode.NoContent);
                case ("POST", "/api/connector/jobs/claim"):
                    Claiming.TrySetResult();
                    try
                    {
                        await Task.Delay(Timeout.Infinite, cancellationToken);
                    }
                    catch (OperationCanceledException)
                    {
                        Interlocked.Increment(ref claimsCancelled);
                        throw;
                    }

                    return new HttpResponseMessage(HttpStatusCode.NoContent);
                default:
                    return new HttpResponseMessage(HttpStatusCode.NotFound);
            }
        }

        #endregion

        #region Private Methods

        private static string NewToken() => RandomNumberGenerator.GetHexString(32);

        private static HttpResponseMessage Ok(object body) =>
            new(HttpStatusCode.OK) { Content = JsonContent.Create(body, options: JsonSerializerOptions.Web) };

        #endregion
    }

    #endregion
}
