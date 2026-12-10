namespace Drover.Connector.Tests;

/// <summary>
/// <see cref="ScreenJobs"/> against a <see cref="FakeScreen"/> and a clock the test moves: what is refused before the
/// screen is touched, the one session and its holder, Pause, the background refusal and typing in pieces. The last
/// region runs screen jobs through a <see cref="ConnectorLoop"/> and the in-process <see cref="FakeServer"/>.
/// </summary>
public sealed class ScreenJobTests : IDisposable
{
    #region Private Fields

    private static readonly ScreenCaller laptop = new(Guid.Parse("11111111-1111-1111-1111-111111111111"), "Sam's laptop", "Sam");

    private static readonly string runA = new('a', 32);

    private static readonly string runB = new('b', 32);

    private static readonly string talkA = new('c', 32);

    private static readonly string talkB = new('d', 32);

    private readonly TempFolder temp = new();

    private readonly FakeScreen screen = new();

    private readonly FakeTimeProvider clock = new(new DateTimeOffset(2026, 12, 10, 9, 0, 0, TimeSpan.Zero));

    private readonly RecordingLogger log = new();

    private readonly ScreenJobs jobs;

    #endregion

    #region Constructors

    public ScreenJobTests() => jobs = new ScreenJobs(screen, log, clock);

    #endregion

    #region Public Methods

    public void Dispose()
    {
        jobs.Dispose();
        temp.Dispose();
    }

    #endregion

    #region Checked Before The Screen

    [Fact]
    public async Task Out_of_range_point_is_refused()
    {
        await Listed();
        await Do(ConnectorJobKinds.ScreenLook, new LocalScreenLookJob(runA, talkA, FakeScreen.Mail));
        var before = screen.Calls.Count;

        var right = await Click(x: 800, y: 10);
        var below = await Click(x: 10, y: 600);
        var negative = await Click(x: -1, y: 10);
        var unseen = await Do(ConnectorJobKinds.ScreenClick, new LocalScreenClickJob(runA, talkA, FakeScreen.Notes, null, 10, 10, "left", false));
        var scrolled = await Do(ConnectorJobKinds.ScreenScroll, new LocalScreenScrollJob(runA, talkA, FakeScreen.Mail, "down", 3, null, 900, 10));

        Note(right).Should().Be("The point (800, 10) is outside the window's last picture, which is 800 by 600 pixels.");
        Note(below).Should().Contain("outside the window's last picture");
        Note(negative).Should().Contain("outside the window's last picture");
        Note(unseen).Should().Be(ScreenJobs.NoPictureYetSentence, "a point means nothing before a picture of that window");
        Note(scrolled).Should().Contain("outside the window's last picture");
        screen.Calls.Should().HaveCount(before, "a refused job never reaches the screen");

        Done(await Click(x: 799, y: 599)).Should().BeTrue("the last pixel of the picture is inside it");
    }

    [Fact]
    public async Task Unknown_key_is_refused()
    {
        await Listed();
        var before = screen.Calls.Count;

        var unknown = await Keys("ctrl", "power");
        var upperCase = await Keys("CTRL", "l");
        var tooMany = await Keys("ctrl", "shift", "alt", "super", "a", "b");
        var none = await Keys();

        Note(unknown).Should().Be(ScreenJobs.UnknownKeySentence);
        Note(upperCase).Should().Be(ScreenJobs.UnknownKeySentence, "the fixed list is in lower case and the computer does not guess");
        Note(tooMany).Should().Be("Press 1 to 5 keys at once.");
        Note(none).Should().Be("Press 1 to 5 keys at once.");
        screen.Calls.Should().HaveCount(before, "a refused job never reaches the screen");

        Done(await Keys("ctrl", "l")).Should().BeTrue();
        screen.Actions.Single().Detail.Should().Be("ctrl+l");
    }

    [Fact]
    public async Task Too_long_text_is_refused()
    {
        await Listed();
        var before = screen.Calls.Count;

        var tooLong = await Type(new string('a', ConnectorLimits.MaxTypedCharacters + 1));
        var empty = await Type(string.Empty);
        var control = await Type("a\u001bb");

        Note(tooLong).Should().Be("The text to type is 1 to 2000 characters long.");
        Note(empty).Should().Be("The text to type is 1 to 2000 characters long.");
        Note(control).Should().Contain("control characters");
        screen.Calls.Should().HaveCount(before, "a refused job never reaches the screen");
    }

    [Fact]
    public async Task A_window_that_was_not_listed_is_refused()
    {
        var beforeAnyList = await Click(element: "e12");
        await Listed();
        var before = screen.Calls.Count;

        var click = await Do(ConnectorJobKinds.ScreenClick, new LocalScreenClickJob(runA, talkA, "w-other", "e12", null, null, "left", false));
        var look = await Do(ConnectorJobKinds.ScreenLook, new LocalScreenLookJob(runA, talkA, "w-other"));
        screen.Open.RemoveAll(window => window.Id == FakeScreen.Mail);
        await Listed();
        var closed = await Click(element: "e12");

        Note(beforeAnyList).Should().Be(ScreenJobs.NotListedSentence);
        Note(click).Should().Be(ScreenJobs.NotListedSentence);
        Error(look).Should().Be(ScreenJobs.NotListedSentence);
        Note(closed).Should().Be(ScreenJobs.NotListedSentence, "only the last list counts");
        screen.Actions.Should().BeEmpty();
        screen.Calls.Count(call => call.Name == "capture").Should().Be(0);
        screen.Calls.Should().HaveCount(before + 2, "only the second list reached the screen");
    }

    [Fact]
    public async Task A_job_that_is_not_what_the_contract_says_is_refused()
    {
        await Listed();
        var before = screen.Calls.Count;

        var noRun = await jobs.Do(ConnectorJobKinds.ScreenClick, JsonSerializer.SerializeToElement(new { window = FakeScreen.Mail, element = "e12", button = "left" }), laptop, Token);
        var wrongShape = await jobs.Do(ConnectorJobKinds.ScreenType, JsonSerializer.SerializeToElement(new { run = runA, conversation = talkA, window = FakeScreen.Mail, text = 12 }), laptop, Token);
        var button = await Do(ConnectorJobKinds.ScreenClick, new LocalScreenClickJob(runA, talkA, FakeScreen.Mail, "e12", null, null, "fourth", false));
        var both = await Do(ConnectorJobKinds.ScreenClick, new LocalScreenClickJob(runA, talkA, FakeScreen.Mail, "e12", 1, 1, "left", false));
        var neither = await Click();
        var direction = await Do(ConnectorJobKinds.ScreenScroll, new LocalScreenScrollJob(runA, talkA, FakeScreen.Mail, "sideways", 3, null, null, null));
        var amount = await Do(ConnectorJobKinds.ScreenScroll, new LocalScreenScrollJob(runA, talkA, FakeScreen.Mail, "down", 21, null, null, null));

        Note(noRun).Should().Be(ScreenJobs.IncompleteSentence);
        Note(wrongShape).Should().Be(ScreenJobs.IncompleteSentence);
        Note(button).Should().Be("The button is left, right or middle.");
        Note(both).Should().Be("Give element, or x and y, not both.");
        Note(neither).Should().Contain("Give element");
        Note(direction).Should().Be("The direction is up or down.");
        Note(amount).Should().Be("Scroll by 1 to 20.");
        screen.Calls.Should().HaveCount(before, "a refused job never reaches the screen");
    }

    [Fact]
    public async Task A_locked_computer_runs_nothing()
    {
        await Listed();
        screen.IsLocked = true;

        var click = await Click(element: "e12");
        var list = await Do(ConnectorJobKinds.ScreenWindows, new LocalScreenJob(runA, talkA));

        Note(click).Should().Be("Sam's laptop is locked.");
        Error(list).Should().Be("Sam's laptop is locked.");
        screen.Actions.Should().BeEmpty();
        screen.Calls.Count(call => call.Name == "windows").Should().Be(1, "only the list before it was locked");
    }

    #endregion

    #region Looking

    [Fact]
    public async Task Windows_are_listed_with_their_ids_and_an_unusable_id_is_left_out()
    {
        screen.Open.Add(new LocalScreenWindow(new string('x', ConnectorLimits.MaxScreenIdCharacters + 1), "Sample app", "Too long an id"));

        var outcome = await Do(ConnectorJobKinds.ScreenWindows, new LocalScreenJob(runA, talkA));

        outcome.IsError.Should().BeFalse();
        outcome.Picture.Should().BeNull();
        outcome.Result.Deserialize<LocalScreenWindowsResult>()!.Windows.Should().Equal(
            new LocalScreenWindow(FakeScreen.Mail, "Mail", "Inbox (sample)"),
            new LocalScreenWindow(FakeScreen.Notes, "Notes", "Shopping (sample)"));
    }

    [Fact]
    public async Task A_look_returns_the_tree_as_text_and_the_picture_beside_it()
    {
        await Listed();

        var window = await Do(ConnectorJobKinds.ScreenLook, new LocalScreenLookJob(runA, talkA, FakeScreen.Mail));
        var display = await Do(ConnectorJobKinds.ScreenLook, new LocalScreenLookJob(runA, talkA, null));

        window.IsError.Should().BeFalse();
        window.Picture.Should().Equal(FakeScreen.Png);
        window.Result.Deserialize<LocalScreenLookResult>().Should().Be(new LocalScreenLookResult(800, 600, FakeScreen.Tree));
        window.Result.GetRawText().Should().NotContain(Convert.ToBase64String(FakeScreen.Png), "the picture is never part of the result");
        display.Picture.Should().Equal(FakeScreen.Png);
        display.Result.Deserialize<LocalScreenLookResult>().Should().Be(new LocalScreenLookResult(800, 600), "the display has a picture only");
    }

    [Theory]
    [InlineData("not a png")]
    [InlineData("too large")]
    [InlineData("too wide")]
    [InlineData("no size")]
    public async Task A_picture_that_cannot_be_sent_is_an_error(string fault)
    {
        await Listed();
        screen.Picture = fault switch
        {
            "not a png" => new ScreenCapture([1, 2, 3, 4, 5, 6, 7, 8, 9], 800, 600, null),
            "too large" => new ScreenCapture([.. FakeScreen.Png, .. new byte[ConnectorLimits.MaxPictureBytes]], 800, 600, null),
            "too wide" => new ScreenCapture(FakeScreen.Png, ConnectorLimits.MaxPictureSide + 1, 600, null),
            _ => new ScreenCapture(FakeScreen.Png, 0, 0, null),
        };

        var outcome = await Do(ConnectorJobKinds.ScreenLook, new LocalScreenLookJob(runA, talkA, FakeScreen.Mail));

        Error(outcome).Should().Be(ScreenJobs.BadPictureSentence);
        outcome.Picture.Should().BeNull();
        Note(await Click(x: 1, y: 1)).Should().Be(ScreenJobs.NoPictureYetSentence, "a picture that was not sent gives a point no meaning");
    }

    [Fact]
    public async Task A_tree_too_long_to_send_is_cut_and_says_so()
    {
        await Listed();
        screen.Picture = new ScreenCapture(FakeScreen.Png, 800, 600, new string('t', ScreenJobs.MaxTreeCharacters + 50));

        var outcome = await Do(ConnectorJobKinds.ScreenLook, new LocalScreenLookJob(runA, talkA, FakeScreen.Mail));

        var tree = outcome.Result.Deserialize<LocalScreenLookResult>()!.Tree!;
        tree.Should().EndWith($"\n{ScreenJobs.TreeCutLine}");
        tree.Length.Should().Be(ScreenJobs.MaxTreeCharacters + 1 + ScreenJobs.TreeCutLine.Length);
    }

    #endregion

    #region One Session, One Holder

    [Fact]
    public async Task Second_run_is_told_the_screen_is_in_use()
    {
        await Listed();
        var hold = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        screen.OnAction = _ => hold.Task;
        var working = Click(element: "e12");
        var before = screen.Calls.Count;

        var otherRun = jobs.Do(ConnectorJobKinds.ScreenWindows, Json(new LocalScreenJob(runB, talkB)), laptop, Token);
        var otherTalk = jobs.Do(ConnectorJobKinds.ScreenKey, Json(new LocalScreenKeyJob(runA, talkB, FakeScreen.Mail, ["enter"])), laptop, Token);
        var otherSpace = jobs.Do(
            ConnectorJobKinds.ScreenType,
            Json(new LocalScreenTypeJob(runA, talkA, FakeScreen.Mail, "hello", null)),
            new ScreenCaller(Guid.Parse("22222222-2222-2222-2222-222222222222"), "Work laptop", "Sam"),
            Token);

        otherRun.IsCompleted.Should().BeTrue("another run is answered at once, while the holder's action is still running");
        otherTalk.IsCompleted.Should().BeTrue();
        otherSpace.IsCompleted.Should().BeTrue();
        Error(await otherRun).Should().Be("Sam's laptop's screen is in use by another conversation.");
        Note(await otherTalk).Should().Be("Sam's laptop's screen is in use by another conversation.");
        Note(await otherSpace).Should().Be("Work laptop's screen is in use by another conversation.", "another space's connector on this computer shares the one session");
        screen.Calls.Should().HaveCount(before, "a run that does not hold the session never reaches the screen");

        hold.SetResult();
        Done(await working).Should().BeTrue();
    }

    [Fact]
    public async Task The_session_ends_120_seconds_after_its_last_job()
    {
        await Listed();
        await Do(ConnectorJobKinds.ScreenLook, new LocalScreenLookJob(runA, talkA, FakeScreen.Mail));

        clock.Advance(TimeSpan.FromSeconds(119));
        Error(await List(runB, talkB)).Should().Be(ScreenJobs.InUseSentence("Sam's laptop"));
        Done(await Click(element: "e12")).Should().BeTrue("the holder's own job keeps the session");

        clock.Advance(TimeSpan.FromSeconds(119));
        Error(await List(runB, talkB)).Should().Be(ScreenJobs.InUseSentence("Sam's laptop"), "a refused job does not shorten or lengthen the session");

        clock.Advance(TimeSpan.FromSeconds(1));
        var click = await Do(ConnectorJobKinds.ScreenClick, new LocalScreenClickJob(runB, talkB, FakeScreen.Mail, null, 10, 10, "left", false));
        Note(click).Should().Be(ScreenJobs.NotListedSentence, "the new session starts with nothing listed and no picture");
        (await List(runB, talkB)).IsError.Should().BeFalse();
        Error(await List(runA, talkA)).Should().Be(ScreenJobs.InUseSentence("Sam's laptop"), "the first run now waits like any other");
    }

    [Fact]
    public async Task A_running_job_keeps_the_session_however_long_it_takes()
    {
        await Listed();
        var hold = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        screen.OnAction = _ => hold.Task;
        var working = Click(element: "e12");

        clock.Advance(TimeSpan.FromSeconds(300));
        Error(await List(runB, talkB)).Should().Be(ScreenJobs.InUseSentence("Sam's laptop"));

        hold.SetResult();
        Done(await working).Should().BeTrue();
    }

    #endregion

    #region The Person Always Wins

    [Fact]
    public async Task Paused_screen_answers_at_once()
    {
        await Listed();
        var before = screen.Calls.Count;

        jobs.Pause();
        var first = jobs.Do(ConnectorJobKinds.ScreenClick, Json(new LocalScreenClickJob(runA, talkA, FakeScreen.Mail, "e12", null, null, "left", false)), laptop, Token);
        var second = jobs.Do(ConnectorJobKinds.ScreenKey, Json(new LocalScreenKeyJob(runA, talkA, FakeScreen.Mail, ["enter"])), laptop, Token);
        var look = jobs.Do(ConnectorJobKinds.ScreenLook, Json(new LocalScreenLookJob(runA, talkA, FakeScreen.Mail)), laptop, Token);
        var other = jobs.Do(ConnectorJobKinds.ScreenWindows, Json(new LocalScreenJob(runB, talkB)), laptop, Token);

        List<Task<LocalJobOutcome>> answers = [first, second, look, other];
        answers.Should().OnlyContain(job => job.IsCompleted, "the run never waits on a paused screen");
        Note(await first).Should().Be(ScreenJobs.TakenBackSentence, "the next action after the pause is told the person took the screen back");
        Note(await second).Should().Be("Sam paused the screen of Sam's laptop.");
        Error(await look).Should().Be("Sam paused the screen of Sam's laptop.");
        Error(await other).Should().Be("Sam paused the screen of Sam's laptop.");
        jobs.Paused.Should().BeTrue();
        screen.Calls.Should().HaveCount(before, "a job for a paused screen never reaches it");

        clock.Advance(TimeSpan.FromMinutes(30));
        Note(await Keys("enter")).Should().Be("Sam paused the screen of Sam's laptop.", "only the person resumes, however long it takes");

        jobs.Resume();
        Note(await Keys("enter")).Should().Be(ScreenJobs.NotListedSentence, "the session ended while the screen was paused");
        await Listed();
        Done(await Keys("enter")).Should().BeTrue();
    }

    [Fact]
    public async Task Focusing_the_bots_window_pauses_between_actions()
    {
        await Listed();
        Done(await Click(element: "e12")).Should().BeTrue();

        screen.HasFocus = FakeScreen.Mail;
        var stopped = await Click(element: "e13");
        var next = await Click(element: "e13");

        Done(stopped).Should().BeFalse();
        Note(stopped).Should().Be(ScreenJobs.TakenBackSentence);
        Note(next).Should().Be("Sam paused the screen of Sam's laptop.");
        jobs.Paused.Should().BeTrue();
        screen.Actions.Should().ContainSingle("the action after the person took the window never ran");
        screen.Releases.Should().Be(1, "stopping lets go of held keys and buttons");
    }

    [Fact]
    public async Task Input_elsewhere_does_not_pause()
    {
        await Listed();

        screen.HasFocus = FakeScreen.Notes;
        var whileInNotes = await Click(element: "e12");
        screen.HasFocus = "a-window-nobody-listed";
        var whileElsewhere = await Type("hello");
        screen.HasFocus = null;
        var whileNowhere = await Keys("enter");

        Done(whileInNotes).Should().BeTrue();
        Done(whileElsewhere).Should().BeTrue();
        Done(whileNowhere).Should().BeTrue();
        jobs.Paused.Should().BeFalse();
        screen.Actions.Should().HaveCount(3);
        screen.Releases.Should().Be(0);
    }

    [Fact]
    public async Task Pause_stops_the_action_that_is_running_and_lets_go()
    {
        await Listed();
        screen.OnAction = _ =>
        {
            jobs.Pause();
            throw new OperationCanceledException("The driver saw the stop.");
        };

        var stopped = await Click(element: "e12");

        Note(stopped).Should().Be(ScreenJobs.TakenBackSentence);
        screen.Actions.Should().BeEmpty();
        screen.Releases.Should().Be(1);
        Note(await Click(element: "e12")).Should().Be("Sam paused the screen of Sam's laptop.", "the person was already told once");
    }

    #endregion

    #region Background First

    [Fact]
    public async Task Background_refusal_is_said_in_words()
    {
        await Listed();
        screen.NeedForeground.Add(FakeScreen.Mail);

        var refused = await Click(element: "e12");

        Done(refused).Should().BeFalse();
        Note(refused).Should().Be("Mail cannot be used in the background.");
        refused.IsError.Should().BeFalse("a refusal the bot can act on is not a failure");
        screen.Actions.Should().ContainSingle().Which.Foreground.Should().BeFalse("nothing moves the person's pointer unless they allowed it");
        screen.Releases.Should().Be(1);
    }

    [Fact]
    public async Task With_take_over_on_it_acts_in_the_foreground_and_its_own_focus_does_not_pause()
    {
        await Listed();
        screen.NeedForeground.Add(FakeScreen.Mail);
        jobs.TakeOver = true;

        var first = await Click(element: "e12");
        var second = await Type("hello");

        Done(first).Should().BeTrue();
        Done(second).Should().BeTrue("the window has focus because the bot brought it forward, not because the person took it");
        screen.Actions.Select(call => (call.Name, call.Foreground)).Should().Equal(
            ("click", false), ("click", true), ("type", false), ("type", true));
        jobs.Paused.Should().BeFalse();

        screen.HasFocus = FakeScreen.Notes;
        Done(await Do(ConnectorJobKinds.ScreenKey, new LocalScreenKeyJob(runA, talkA, FakeScreen.Notes, ["enter"]))).Should().BeFalse("the person is in Notes");
    }

    [Fact]
    public async Task After_the_person_leaves_and_returns_to_a_window_the_bot_brought_forward_it_pauses()
    {
        await Listed();
        screen.NeedForeground.Add(FakeScreen.Mail);
        jobs.TakeOver = true;
        Done(await Click(element: "e12")).Should().BeTrue();

        screen.HasFocus = FakeScreen.Notes;
        Done(await Click(element: "e12")).Should().BeTrue("the person works in Notes, and the bot brings Mail forward again");
        screen.HasFocus = null;
        jobs.TakeOver = false;
        screen.NeedForeground.Clear();
        Done(await Click(element: "e12")).Should().BeTrue("focus is elsewhere");
        screen.HasFocus = FakeScreen.Mail;

        Note(await Click(element: "e12")).Should().Be(ScreenJobs.TakenBackSentence, "this focus is the person's own");
    }

    #endregion

    #region Typing

    [Fact]
    public async Task Typing_stops_between_chunks()
    {
        await Listed();
        var text = string.Concat(Enumerable.Range(0, 80).Select(index => (char)('a' + (index % 26))));
        screen.OnAction = call =>
        {
            if (screen.Actions.Count() == 1)
            {
                jobs.Pause();
            }

            return Task.CompletedTask;
        };

        var stopped = await Type(text);

        Done(stopped).Should().BeFalse();
        Note(stopped).Should().Be(ScreenJobs.TakenBackSentence);
        screen.Actions.Select(call => call.Detail).Should().Equal(text[..32], text[32..64]);
        screen.Releases.Should().Be(1, "stopping lets go of any held modifier key and mouse button");
        jobs.Paused.Should().BeTrue();
    }

    [Fact]
    public async Task Typing_stops_between_chunks_when_the_person_focuses_the_window()
    {
        await Listed();
        screen.OnAction = _ =>
        {
            screen.HasFocus = FakeScreen.Mail;
            return Task.CompletedTask;
        };

        var stopped = await Type(new string('a', 100));

        Note(stopped).Should().Be(ScreenJobs.TakenBackSentence);
        screen.Actions.Should().ContainSingle().Which.Detail.Should().HaveLength(32);
        screen.Releases.Should().Be(1);
    }

    [Fact]
    public async Task A_text_is_typed_whole_in_pieces_of_at_most_32_characters()
    {
        await Listed();
        var text = $"{new string('a', 31)}\U0001F600{new string('b', 40)}\nend\t.";

        Done(await Type(text)).Should().BeTrue();

        var pieces = screen.Actions.Select(call => call.Detail!).ToList();
        string.Concat(pieces).Should().Be(text);
        pieces.Should().OnlyContain(piece => piece.Length <= ConnectorLimits.TypedChunkCharacters);
        pieces[0].Should().HaveLength(31, "a piece never ends in the middle of one character");
        screen.Releases.Should().Be(0);
    }

    [Fact]
    public async Task A_failure_lets_go_and_says_nothing_of_what_was_typed()
    {
        await Listed();
        screen.OnAction = call => throw new InvalidOperationException($"The driver failed while typing {call.Detail}");

        var failed = await Type("a-sample-secret");

        Error(failed).Should().Be(ScreenJobs.FailedSentence);
        screen.Releases.Should().Be(1);
        log.Lines.Should().NotBeEmpty().And.NotContain(line => line.Contains("a-sample-secret", StringComparison.Ordinal));
    }

    [Fact]
    public async Task A_cancelled_job_lets_go_before_it_ends()
    {
        await Listed();
        using var cancel = CancellationTokenSource.CreateLinkedTokenSource(Token);
        screen.OnAction = async _ =>
        {
            await cancel.CancelAsync();
            cancel.Token.ThrowIfCancellationRequested();
        };

        var typing = () => jobs.Do(ConnectorJobKinds.ScreenType, Json(new LocalScreenTypeJob(runA, talkA, FakeScreen.Mail, "hello", null)), laptop, cancel.Token);

        await typing.Should().ThrowAsync<OperationCanceledException>();
        screen.Releases.Should().Be(1);
        jobs.Paused.Should().BeFalse("the server cancelled the job; the person did not stop it");
    }

    #endregion

    #region Through The Loop

    [Fact]
    public async Task The_connector_reports_its_screen_when_one_is_supplied()
    {
        var (server, http, tokens) = await Paired();

        await WithLoop(server, http, tokens, jobs, () => server.Queue(ConnectorJobKinds.ScreenWindows, new LocalScreenJob(runA, talkA)));

        server.States.Should().ContainSingle().Which.Screen.Should().Be(new ConnectorScreenItem(2560, 1440, LocalProcess.Platform));
        http.Dispose();
    }

    [Fact]
    public async Task Without_a_screen_it_reports_none_and_refuses_a_screen_job_in_words()
    {
        var (server, http, tokens) = await Paired();

        var result = await WithLoop(server, http, tokens, null, () => server.Queue(ConnectorJobKinds.ScreenWindows, new LocalScreenJob(runA, talkA)));

        server.States.Should().ContainSingle().Which.Screen.Should().BeNull();
        result.IsError.Should().BeTrue();
        result.Result.GetProperty("error").GetString().Should().Be(ScreenJobs.NoScreenSentence);
        http.Dispose();
    }

    [Fact]
    public async Task A_look_posts_the_png_as_the_results_picture_and_writes_it_nowhere()
    {
        var (server, http, tokens) = await Paired();
        var filesBefore = Files();

        var look = await WithLoop(server, http, tokens, jobs, async () =>
        {
            await server.Queue(ConnectorJobKinds.ScreenWindows, new LocalScreenJob(runA, talkA)).WaitAsync(TimeSpan.FromSeconds(10), Token);
            await server.Queue(ConnectorJobKinds.ScreenType, new LocalScreenTypeJob(runA, talkA, FakeScreen.Mail, "a-sample-secret", null)).WaitAsync(TimeSpan.FromSeconds(10), Token);
            return await server.Queue(ConnectorJobKinds.ScreenLook, new LocalScreenLookJob(runA, talkA, FakeScreen.Mail));
        });

        look.IsError.Should().BeFalse();
        look.Picture.Should().Equal(FakeScreen.Png);
        look.Result.Deserialize<LocalScreenLookResult>().Should().Be(new LocalScreenLookResult(800, 600, FakeScreen.Tree));
        look.Result.GetRawText().Should().NotContain(Convert.ToBase64String(FakeScreen.Png));
        Files().Should().Equal(filesBefore, "neither the picture nor the tree is written to this computer's disk");
        log.Lines.Should().NotBeEmpty("the loop prints one line per job");
        log.Lines.Should().NotContain(line =>
            line.Contains(Convert.ToBase64String(FakeScreen.Png), StringComparison.Ordinal)
            || line.Contains("a-sample-secret", StringComparison.Ordinal)
            || line.Contains("Reply", StringComparison.Ordinal));
        http.Dispose();
    }

    [Fact]
    public async Task A_routine_never_gets_the_screen_whatever_this_computer_lets_routines_do()
    {
        var (server, http, tokens) = await Paired();

        var result = await WithLoop(
            server,
            http,
            tokens,
            jobs,
            () => server.Queue(ConnectorJobKinds.ScreenWindows, new LocalScreenJob(runA, talkA), unattended: true),
            allowRoutines: true);

        result.IsError.Should().BeTrue();
        result.Result.GetProperty("error").GetString().Should().Be(ScreenJobs.RoutineSentence);
        screen.Calls.Should().BeEmpty();
        http.Dispose();
    }

    [Fact]
    public async Task The_sentences_name_the_computer_and_the_person_as_the_server_did_at_pairing()
    {
        var (server, http, tokens) = await Paired();
        jobs.Pause();

        var result = await WithLoop(server, http, tokens, jobs, () => server.Queue(ConnectorJobKinds.ScreenWindows, new LocalScreenJob(runA, talkA)));

        result.Result.GetProperty("error").GetString().Should().Be("Sample person paused the screen of Test laptop.");
        http.Dispose();
    }

    #endregion

    #region Private Methods

    private static CancellationToken Token => TestContext.Current.CancellationToken;

    private static JsonElement Json<T>(T request) => JsonSerializer.SerializeToElement(request);

    private Task<LocalJobOutcome> Do<T>(string kind, T request) => jobs.Do(kind, Json(request), laptop, Token);

    private Task<LocalJobOutcome> List(string run, string talk) => Do(ConnectorJobKinds.ScreenWindows, new LocalScreenJob(run, talk));

    private async Task Listed() => (await List(runA, talkA)).IsError.Should().BeFalse();

    private Task<LocalJobOutcome> Click(string? element = null, int? x = null, int? y = null) =>
        Do(ConnectorJobKinds.ScreenClick, new LocalScreenClickJob(runA, talkA, FakeScreen.Mail, element, x, y, "left", false));

    private Task<LocalJobOutcome> Type(string text) =>
        Do(ConnectorJobKinds.ScreenType, new LocalScreenTypeJob(runA, talkA, FakeScreen.Mail, text, null));

    private Task<LocalJobOutcome> Keys(params string[] keys) =>
        Do(ConnectorJobKinds.ScreenKey, new LocalScreenKeyJob(runA, talkA, FakeScreen.Mail, keys));

    private static bool Done(LocalJobOutcome outcome) =>
        !outcome.IsError && outcome.Result.TryGetProperty("done", out var done) && done.GetBoolean();

    /// <summary>The sentence of a refused action, which is a result and not an error.</summary>
    private static string? Note(LocalJobOutcome outcome)
    {
        outcome.IsError.Should().BeFalse("a refused action is not an error");
        outcome.Result.GetProperty("done").GetBoolean().Should().BeFalse();
        return outcome.Result.GetProperty("note").GetString();
    }

    private static string? Error(LocalJobOutcome outcome)
    {
        outcome.IsError.Should().BeTrue();
        return outcome.Result.GetProperty("error").GetString();
    }

    private string Site => Directory.CreateDirectory(Path.Combine(temp.Path, "site")).FullName;

    private List<string> Files() =>
        [.. Directory.EnumerateFiles(temp.Path, "*", SearchOption.AllDirectories).Order(StringComparer.Ordinal)];

    private async Task<(FakeServer Server, HttpClient Http, FileTokenStore Tokens)> Paired()
    {
        var server = new FakeServer();
        var tokens = new FileTokenStore(Path.Combine(temp.Path, "config", "credential.json"));
        var http = server.Client();
        await ConnectorApi.Pair(http, tokens, "ABCD-EFGH-JKLM", "Test laptop", null, Token);
        return (server, http, tokens);
    }

    private async Task<ConnectorJobResultRequest> WithLoop(
        FakeServer server,
        HttpClient http,
        FileTokenStore tokens,
        ScreenJobs? offered,
        Func<Task<ConnectorJobResultRequest>> queue,
        bool allowRoutines = false)
    {
        var guard = new FolderGuard([new ConnectorFolderItem("site", Site)], Path.Combine(temp.Path, "config"));
        using var stop = CancellationTokenSource.CreateLinkedTokenSource(Token);
        using var api = new ConnectorApi(http, tokens, TimeProvider.System);
        using var loop = new ConnectorLoop(api, new ConnectorSettings([], [], null, AllowRoutines: allowRoutines), guard, tokens, log, screen: offered);
        var running = loop.Run(stop.Token);
        var result = await queue().WaitAsync(TimeSpan.FromSeconds(10), Token);
        await stop.CancelAsync();
        await running;
        return result;
    }

    #endregion
}
