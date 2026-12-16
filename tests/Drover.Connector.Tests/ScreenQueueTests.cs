namespace Drover.Connector.Tests;

/// <summary>
/// The job that carries several actions: the computer does them in order by itself, each as its own job would be
/// done, watches the window's tree for what a step waits for, and stops at the first step it cannot carry out.
/// </summary>
public sealed class ScreenQueueTests : IDisposable
{
    #region Private Fields

    private static readonly ScreenCaller laptop = new(Guid.Parse("11111111-1111-1111-1111-111111111111"), "Sam's phone", "Sam");

    private static readonly string run = new('a', 32);

    private static readonly string talk = new('c', 32);

    private readonly FakeScreen screen = new();

    private readonly FakeTimeProvider clock = new(new DateTimeOffset(2026, 12, 16, 9, 0, 0, TimeSpan.Zero));

    private readonly RecordingLogger log = new();

    private readonly ScreenJobs jobs;

    #endregion

    #region Constructors

    public ScreenQueueTests()
    {
        var allowed = new AllowedApps(null, log);
        allowed.Add(FakeScreen.MailApp, "Mail");
        jobs = new ScreenJobs(screen, log, clock, allowed);
    }

    #endregion

    #region Properties

    private static CancellationToken Token => TestContext.Current.CancellationToken;

    #endregion

    #region Public Methods

    public void Dispose() => jobs.Dispose();

    #endregion

    #region Carried Out In Order

    [Fact]
    public async Task Every_step_is_done_in_order_and_the_screen_comes_back()
    {
        await Listed();

        var result = await Queue(
            new LocalScreenQueueStep(ScreenQueueActions.Click) { Element = "e12" },
            new LocalScreenQueueStep(ScreenQueueActions.Type) { Element = "e13", Text = "sample" },
            new LocalScreenQueueStep(ScreenQueueActions.Key) { Keys = ["enter"] },
            new LocalScreenQueueStep(ScreenQueueActions.Scroll) { Direction = "down", Amount = 2 });

        result.Should().BeEquivalentTo(new LocalScreenQueueResult(4, ScreenQueueStops.Done, Tree: FakeScreen.Tree));
        screen.Actions.Select(action => action.Name).Should().Equal("click", "type", "key", "scroll");
    }

    [Fact]
    public async Task A_step_finds_its_control_by_the_text_it_shows()
    {
        await Listed();

        var result = await Queue(new LocalScreenQueueStep(ScreenQueueActions.Click) { On = "reply" });

        result.Ran.Should().Be(1);
        screen.Actions.Single().Detail.Should().StartWith("e12", "the text named the Reply button, whatever its case");
    }

    [Fact]
    public async Task A_step_acts_the_moment_the_screen_shows_what_it_watches_for()
    {
        await Listed();
        screen.OnTree = read => read < 4 ? "window \"Loading (sample)\"" : FakeScreen.Tree;

        var running = Queue(new LocalScreenQueueStep(ScreenQueueActions.Click) { See = "Inbox", On = "Reply", WaitMs = 5000 });
        await Advance(running);

        (await running).Should().BeEquivalentTo(new LocalScreenQueueResult(1, ScreenQueueStops.Done, Tree: FakeScreen.Tree));
        clock.GetUtcNow().Should().BeBefore(new DateTimeOffset(2026, 12, 16, 9, 0, 1, TimeSpan.Zero), "it did not wait out its five seconds");
    }

    [Fact]
    public async Task A_step_waits_for_text_to_go()
    {
        await Listed();
        screen.OnTree = read => read < 3 ? $"{FakeScreen.Tree}\n  text \"Sending (sample)\"" : FakeScreen.Tree;

        var running = Queue(new LocalScreenQueueStep(ScreenQueueActions.Click) { Gone = "Sending", Element = "e12", WaitMs = 5000 });
        await Advance(running);

        (await running).Ran.Should().Be(1);
    }

    #endregion

    #region Stopping

    [Fact]
    public async Task A_wait_that_runs_out_ends_the_queue_there()
    {
        await Listed();

        var running = Queue(
            new LocalScreenQueueStep(ScreenQueueActions.Click) { Element = "e12" },
            new LocalScreenQueueStep(ScreenQueueActions.Click) { See = "Sent (sample)", On = "Reply", WaitMs = 300 },
            new LocalScreenQueueStep(ScreenQueueActions.Click) { Element = "e13" });
        await Advance(running);
        var result = await running;

        result.Ran.Should().Be(1);
        result.Stop.Should().Be(ScreenQueueStops.Timeout);
        result.Note.Should().Contain("Step 2").And.Contain("300 ms");
        result.Tree.Should().Be(FakeScreen.Tree, "the server decides from the screen as it is now");
        screen.Actions.Should().ContainSingle("the step after the one that stopped is not done");
    }

    [Fact]
    public async Task A_failure_at_a_later_step_does_not_hide_the_steps_already_done()
    {
        await Listed();
        var clicks = 0;
        screen.OnAction = _ => ++clicks == 2 ? throw new InvalidOperationException("typed text (sample)") : Task.CompletedTask;

        var result = await Queue(
            new LocalScreenQueueStep(ScreenQueueActions.Click) { Element = "e12" },
            new LocalScreenQueueStep(ScreenQueueActions.Click) { Element = "e13" },
            new LocalScreenQueueStep(ScreenQueueActions.Click) { Element = "e12" });

        result.Ran.Should().Be(1, "the server would do the first step again if it were not told");
        result.Stop.Should().Be(ScreenQueueStops.Refused);
        result.Note.Should().Be(ScreenJobs.FailedSentence, "the failure's own words may quote the screen");
    }

    [Fact]
    public async Task Steps_that_together_take_too_long_end_the_queue()
    {
        await Listed();
        var pause = new LocalScreenQueueStep(ScreenQueueActions.Wait) { Ms = ConnectorLimits.MaxQueueWaitMs };

        var running = Queue(pause, pause, pause, pause);

        for (var second = 0; second < 400 && !running.IsCompleted; second++)
        {
            clock.Advance(TimeSpan.FromSeconds(1));
            await Task.Delay(1, Token);
        }

        var result = await running;

        result.Stop.Should().Be(ScreenQueueStops.Timeout);
        result.Ran.Should().Be(ConnectorLimits.MaxQueueMs / ConnectorLimits.MaxQueueWaitMs);
        result.Note.Should().Be(ScreenJobs.QueueTimeSentence);
    }

    [Fact]
    public async Task A_quoted_name_takes_only_the_control_named_exactly_that()
    {
        await Listed();
        screen.OnTree = _ => "button \"Save and send\" [e1]";

        var other = await Queue(new LocalScreenQueueStep(ScreenQueueActions.Click) { On = "\"Save\"", WaitMs = 0 });

        other.Stop.Should().Be(ScreenQueueStops.Timeout, "a control whose name only holds the words is another control");
        screen.Actions.Should().BeEmpty();

        screen.OnTree = _ => "button \"Save and send\" [e1]\nbutton \"Save\" [e2]";

        var exact = await Queue(new LocalScreenQueueStep(ScreenQueueActions.Click) { On = "\"Save\"", WaitMs = 0 });

        exact.Stop.Should().Be(ScreenQueueStops.Done);
        screen.Actions.Should().ContainSingle().Which.Detail.Should().Contain("e2");
    }

    [Fact]
    public async Task Text_that_fits_more_than_one_control_is_not_guessed_at()
    {
        await Listed();
        screen.OnTree = _ => "button \"Save draft\" [e1]\nbutton \"Save and send\" [e2]";

        var result = await Queue(new LocalScreenQueueStep(ScreenQueueActions.Click) { On = "Save", WaitMs = 0 });

        result.Ran.Should().Be(0);
        result.Stop.Should().Be(ScreenQueueStops.Ambiguous);
        screen.Actions.Should().BeEmpty();
    }

    [Fact]
    public async Task The_exact_name_wins_over_a_longer_one()
    {
        await Listed();
        screen.OnTree = _ => "button \"Save\" [e1]\nbutton \"Save and send\" [e2]";

        (await Queue(new LocalScreenQueueStep(ScreenQueueActions.Click) { On = "Save" })).Ran.Should().Be(1);

        screen.Actions.Single().Detail.Should().StartWith("e1,");
    }

    [Fact]
    public async Task A_refused_step_ends_the_queue_with_the_computers_sentence()
    {
        await Listed();
        screen.SecureElements.Add("e13");

        var result = await Queue(
            new LocalScreenQueueStep(ScreenQueueActions.Click) { Element = "e12" },
            new LocalScreenQueueStep(ScreenQueueActions.Type) { Element = "e13", Text = "sample" });

        result.Ran.Should().Be(1);
        result.Stop.Should().Be(ScreenQueueStops.Refused);
        result.Reason.Should().Be(ConnectorRefusalCodes.NeedsPerson, "a password field is the person's to fill");
        screen.Actions.Should().ContainSingle();
    }

    [Fact]
    public async Task A_paused_screen_does_nothing_of_a_queue()
    {
        await Listed();
        jobs.Pause();

        var outcome = await jobs.Do(ConnectorJobKinds.ScreenQueue, Json(Job(new LocalScreenQueueStep(ScreenQueueActions.Click) { Element = "e12" })), laptop, Token);

        outcome.Result.GetProperty("done").GetBoolean().Should().BeFalse();
        outcome.Result.GetProperty("reason").GetString().Should().Be(ConnectorRefusalCodes.Paused);
        screen.Actions.Should().BeEmpty();
    }

    #endregion

    #region Checked Before The Screen

    [Fact]
    public async Task A_queue_does_not_mix_points_with_watching_the_tree()
    {
        await Listed();
        var before = screen.Calls.Count;

        var outcome = await jobs.Do(
            ConnectorJobKinds.ScreenQueue,
            Json(Job(
                new LocalScreenQueueStep(ScreenQueueActions.Click) { X = 10, Y = 10 },
                new LocalScreenQueueStep(ScreenQueueActions.Click) { On = "Reply" })),
            laptop,
            Token);

        outcome.Result.GetProperty("note").GetString().Should().Be(ScreenJobs.QueueMixSentence);
        screen.Calls.Count.Should().Be(before, "the screen was not touched");
    }

    [Theory]
    [InlineData("fly")]
    [InlineData("")]
    public async Task An_unknown_action_is_refused_before_anything_is_done(string action)
    {
        await Listed();

        var outcome = await jobs.Do(
            ConnectorJobKinds.ScreenQueue,
            Json(Job(new LocalScreenQueueStep(ScreenQueueActions.Click) { Element = "e12" }, new LocalScreenQueueStep(action))),
            laptop,
            Token);

        Unqueued(outcome);
        screen.Actions.Should().BeEmpty();
    }

    [Fact]
    public async Task A_queue_of_no_steps_or_too_many_is_refused()
    {
        await Listed();
        var many = Enumerable.Repeat(new LocalScreenQueueStep(ScreenQueueActions.Click) { Element = "e12" }, ConnectorLimits.MaxQueueSteps + 1).ToArray();

        Unqueued(await jobs.Do(ConnectorJobKinds.ScreenQueue, Json(Job()), laptop, Token));
        Unqueued(await jobs.Do(ConnectorJobKinds.ScreenQueue, Json(Job(many)), laptop, Token));
        screen.Actions.Should().BeEmpty();
    }

    #endregion

    #region Touches

    [Fact]
    public async Task A_held_press_and_a_pinch_reach_the_screen_as_fingers()
    {
        await Listed();

        var result = await Queue(
            new LocalScreenQueueStep(ScreenQueueActions.Touch) { Strokes = [new([new("e12")], 1500)] },
            new LocalScreenQueueStep(ScreenQueueActions.Touch)
            {
                Strokes =
                [
                    new([new(Dx: -0.05), new(Dx: -0.3)], 400),
                    new([new(Dx: 0.05), new(Dx: 0.3)], 400),
                ],
            });

        result.Ran.Should().Be(2);
        screen.Actions.Select(action => action.Detail).Should().Equal(
            "e12, 0/0/1500",
            ",+-0.05,0>,+-0.3,0 0/0/400 | ,+0.05,0>,+0.3,0 0/0/400");
    }

    [Fact]
    public async Task A_drag_holds_still_first_and_names_both_ends_by_text()
    {
        await Listed();

        var result = await Queue(new LocalScreenQueueStep(ScreenQueueActions.Touch)
        {
            Strokes = [new([new(On: "Reply"), new(On: "Search")], 500, 0, 650)],
            WaitMs = 0,
        });

        result.Ran.Should().Be(1);
        screen.Actions.Single().Detail.Should().Be("e12,>e13, 0/650/500");
    }

    [Fact]
    public async Task A_screen_that_takes_no_touches_says_so()
    {
        await Listed();
        screen.NoTouch = true;

        var result = await Queue(new LocalScreenQueueStep(ScreenQueueActions.Touch) { Strokes = [new([new("e12")], 300)] });

        result.Ran.Should().Be(0);
        result.Note.Should().Be(IScreen.NoTouchSentence);
    }

    [Theory]
    [InlineData(0, 100, 0, 0)]
    [InlineData(1, 0, 0, 0)]
    [InlineData(1, 100, 0, 40_000)]
    [InlineData(17, 100, 0, 0)]
    public async Task A_touch_out_of_bounds_is_not_sent(int points, int ms, int startMs, int holdMs)
    {
        await Listed();
        List<LocalScreenPoint> places = [.. Enumerable.Repeat(new LocalScreenPoint("e12"), points)];

        var result = await Queue(new LocalScreenQueueStep(ScreenQueueActions.Touch) { Strokes = [new(places, ms, startMs, holdMs)] });

        result.Ran.Should().Be(0);
        result.Note.Should().Be(ScreenJobs.TouchSentence);
        screen.Actions.Should().BeEmpty();
    }

    [Fact]
    public async Task A_wait_step_touches_nothing_and_takes_its_time()
    {
        await Listed();

        var running = Queue(
            new LocalScreenQueueStep(ScreenQueueActions.Wait) { Ms = 400 },
            new LocalScreenQueueStep(ScreenQueueActions.Click) { Element = "e12" });
        running.IsCompleted.Should().BeFalse();
        await Advance(running);

        (await running).Ran.Should().Be(2);
        screen.Actions.Should().ContainSingle();
    }

    #endregion

    #region A Picture After

    [Fact]
    public async Task A_queue_that_asks_for_a_picture_brings_one_at_the_size_asked()
    {
        await Listed();
        screen.Sized = ask => new ScreenCapture(FakeScreen.Jpeg, ask.Side, 300, null) { MediaType = PictureFormat.Jpeg };

        var outcome = await jobs.Do(
            ConnectorJobKinds.ScreenQueue,
            Json(Job(new LocalScreenQueueStep(ScreenQueueActions.Click) { Element = "e12" }) with { Picture = true, Side = 640, Quality = 70 }),
            laptop,
            Token);

        outcome.Picture.Should().Equal(FakeScreen.Jpeg);
        var result = outcome.Result.Deserialize<LocalScreenQueueResult>()!;
        result.Width.Should().Be(640);
        result.Tree.Should().Be(FakeScreen.Tree);
        screen.Asks.Single().Should().Be(new ScreenPictureAsk(640, 70));

        // The picture's size is what a later point is checked against.
        (await Queue(new LocalScreenQueueStep(ScreenQueueActions.Click) { X = 639, Y = 299 })).Ran.Should().Be(1);
        (await Queue(new LocalScreenQueueStep(ScreenQueueActions.Click) { X = 640, Y = 10 })).Ran.Should().Be(0);
    }

    #endregion

    #region Reading A Tree's Text

    [Theory]
    [InlineData("- [3] button Send\n- [7] textfield Name", "send", "3")]
    [InlineData("button \"Play\" [e4] at 120,300\nbutton \"Quit\" [e5] at 400,300", "Quit", "e5")]
    [InlineData("text \"Play\"\nbutton \"Play\" [e4]", "Play", "e4")]
    [InlineData("button \"Play\" [e4]", "Stop", null)]
    public void An_element_is_found_by_the_text_of_its_line(string tree, string text, string? element)
    {
        ScreenTreeText.Read(tree).Element(text).Should().Be((element, false));
    }

    [Fact]
    public void Text_in_a_line_with_no_id_is_seen_but_names_no_element()
    {
        var tree = ScreenTreeText.Read("window \"Inbox (sample)\"\n  text \"3 unread\"");

        tree.Shows("unread").Should().BeTrue();
        tree.Shows("Sent").Should().BeFalse();
        tree.Element("unread").Should().Be(((string?)null, false));
    }

    #endregion

    #region Private Methods

    private static JsonElement Json<T>(T request) => JsonSerializer.SerializeToElement(request);

    private static LocalScreenQueueJob Job(params LocalScreenQueueStep[] steps) => new(run, talk, FakeScreen.Mail, steps);

    /// <summary>A queue that did nothing still answers as a queue, so the server knows this computer knows the job.</summary>
    private static void Unqueued(LocalJobOutcome outcome)
    {
        outcome.Result.GetProperty("stop").GetString().Should().Be(ScreenQueueStops.Refused);
        outcome.Result.GetProperty("ran").GetInt32().Should().Be(0);
    }

    private async Task Listed() =>
        (await jobs.Do(ConnectorJobKinds.ScreenWindows, Json(new LocalScreenJob(run, talk)), laptop, Token)).IsError.Should().BeFalse();

    private async Task<LocalScreenQueueResult> Queue(params LocalScreenQueueStep[] steps)
    {
        var outcome = await jobs.Do(ConnectorJobKinds.ScreenQueue, Json(Job(steps)), laptop, Token);
        outcome.IsError.Should().BeFalse();
        outcome.Result.TryGetProperty("stop", out _).Should().BeTrue(outcome.Result.GetRawText());
        return outcome.Result.Deserialize<LocalScreenQueueResult>()!;
    }

    /// <summary>Moves the clock on in small steps until the job ends, as time passing would.</summary>
    private async Task Advance(Task running)
    {
        for (var step = 0; step < 2000 && !running.IsCompleted; step++)
        {
            clock.Advance(TimeSpan.FromMilliseconds(20));
            await Task.Yield();
        }
    }

    #endregion
}
