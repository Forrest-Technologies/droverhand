namespace Drover.Presentation.Tests.ViewModels;

/// <summary>
/// The Activity lists against a stand-in server: waiting calls, runs a page at a time, filters in the address,
/// bulk answers, and rows that stay put when newer runs arrive.
/// </summary>
public sealed class ActivityViewModelTests : ViewModelTest
{
    #region Private Fields

    private static readonly string runs = $"/api/spaces/{SpaceId}/runs";

    private static readonly string waiting = $"/api/spaces/{SpaceId}/runs/waiting";

    private static readonly string bots = $"/api/spaces/{SpaceId}/bots";

    private static readonly Guid botId = Id(50);

    #endregion

    #region Tests

    [Fact]
    public async Task Groups_waiting_items_and_live_runs_and_handles_empty_filtered_state()
    {
        var call = Call(1, "approval", "sandbox.run", """{"command":"ls"}""");
        var live = Run(2, "running", "message", "Check the gates.");
        Ready(new RunPage([live], null), new WaitingPage([call], null));
        Server.Answer("GET", $"{runs}?outcome=cancelled", new RunPage([], null));
        using var screen = Screen();

        await screen.Open();

        screen.State.Should().Be(ActivityState.Listed);
        screen.WaitingHeading.Should().Be("Waiting for you (1)");
        var row = screen.Waiting.Should().ContainSingle().Subject;
        row.Sentence.Should().Be("Sample bot asks to run a command");
        row.CanApprove.Should().BeTrue();
        row.SelectName.Should().Be("Select: Sample bot asks to run a command");
        var listed = screen.Runs.Should().ContainSingle().Subject;
        listed.Outcome.Should().Be("Working");
        listed.Started.Should().Be("You asked");
        listed.Line.Should().Be("Sample bot. You asked: Check the gates.");
        listed.Name.Should().Be("Working, Sample bot. You asked: Check the gates.");
        (screen.RunWindow.Earlier + screen.RunWindow.Shown.Count + screen.RunWindow.Later).Should().Be(screen.Runs.Count);

        await screen.ChooseOutcome("cancelled");

        screen.State.Should().Be(ActivityState.NoMatch);
        screen.Runs.Should().BeEmpty();
        screen.Waiting.Should().ContainSingle();
        screen.Address.Should().Be("/activity?outcome=cancelled");
        ActivityViewModel.NoMatchTitle.Should().Be("No runs match these filters");
        ActivityViewModel.ClearFiltersLabel.Should().Be("Clear filters");
        Navigator.Current.Should().Be("/activity?outcome=cancelled");

        await screen.ClearFilters();

        screen.State.Should().Be(ActivityState.Listed);
        screen.HasFilters.Should().BeFalse();
        screen.Runs.Should().ContainSingle().Which.Id.Should().Be(live.Id);
        screen.Address.Should().Be("/activity");
    }

    [Fact]
    public async Task Filters_from_the_address_are_sent_with_the_list()
    {
        var bot = Id(7);
        var first = Run(1, "failed", "message", "Look at the log.", bot, error: new RunProblem("internal", "The model did not answer."));
        var second = Run(2, "failed", "message", "Look again.", bot);
        var filtered = $"{runs}?botId={bot}&outcome=failed&started=message";
        var earlier = $"{runs}?after={first.Id}&botId={bot}&outcome=failed&started=message";
        Ready();
        Server.Answer("GET", filtered, new RunPage([first], first.Id));
        Server.Answer("GET", earlier, new RunPage([second], null));
        Navigator.NavigateTo($"/activity?bot={bot}&outcome=failed&started=message");
        using var screen = Screen();

        await screen.Open();

        screen.Bot.Should().Be(bot);
        screen.Outcome.Should().Be("failed");
        screen.Started.Should().Be("message");
        ActivityQuery.Read(screen.Address).Should().Be(new ActivityQuery(bot, "failed", "message"));
        screen.Runs.Should().ContainSingle().Which.Outcome.Should().Be("Failed: The model did not answer.");
        Server.Addresses.Should().Contain($"GET {filtered}");

        await screen.ShowEarlierRuns();

        screen.Runs.Select(row => row.Id).Should().Equal(first.Id, second.Id);
        Server.Addresses.Should().Contain($"GET {earlier}");
        (screen.RunWindow.Earlier + screen.RunWindow.Shown.Count + screen.RunWindow.Later).Should().Be(2);
    }

    [Fact]
    public async Task A_run_says_how_it_started()
    {
        var parent = Id(8);
        var child = Id(9);
        var routine = Id(10);
        var called = Id(11);
        var page = new RunPage(
            [
                Run(1, "completed", "message", "Write the note.", parent, "Lead"),
                Run(2, "completed", "schedule", "Send the brief.", parent, "Lead", routine),
                Run(3, "completed", "schedule", "A delivery arrived.", parent, "Lead", called),
                Run(4, "completed", "delegation", "Check the figures.", child, "Scout"),
                Run(5, "completed", "initiative", "Plan the day.", parent, "Lead"),
            ],
            null);
        Ready(
            page,
            bots: [Bot("Lead", parent), Bot("Scout", child, parent)]);
        Server.Answer("GET", $"/api/spaces/{SpaceId}/schedules/page", new SchedulePage(
            [
                Schedule(routine, parent, "0 8 * * 1-5"),
                Schedule(called, parent, string.Empty, "call"),
            ],
            null));
        using var screen = Screen();

        await screen.Open();

        screen.Runs.Select(row => row.Started).Should().Equal(
            "You asked",
            "Routine: Every weekday at 08:00, UTC",
            "Called from outside",
            "Lead handed it over",
            "On its own");
    }

    [Fact]
    public async Task A_bulk_confirmation_lists_every_selected_call_and_sends_nothing_until_confirm()
    {
        var first = Call(1, "approval", "sandbox.run", """{"command":"ls"}""");
        var second = Call(2, "approval", "sandbox.write_file", """{"path":"/tmp/data"}""");
        Ready(calls: new WaitingPage([first, second], null));
        using var screen = Screen();
        await screen.Open();

        screen.Select(second.Id);
        screen.Select(first.Id);
        screen.BeginApprove();

        screen.Selection.Should().Be("2 selected");
        ActivityViewModel.ApproveSelectedLabel.Should().Be("Approve selected");
        screen.Confirmation.Should().NotBeNull();
        var confirmation = screen.Confirmation!;
        confirmation.Title.Should().Be("Approve 2 calls?");
        confirmation.Lines.Select(line => line.Id).Should().Equal(first.Id, second.Id);
        confirmation.Lines.Select(line => line.Sentence).Should().Equal(
            "Sample bot asks to run a command",
            "Sample bot asks to write a file");
        confirmation.Lines.Select(line => line.Arguments).Should().Equal(first.Arguments, second.Arguments);
        Server.Requests.Should().NotContain(request => request.Method == "POST");
    }

    [Fact]
    public async Task A_call_decided_elsewhere_drops_out_and_the_result_names_it()
    {
        var first = Call(1, "approval", "sandbox.run", """{"command":"ls"}""");
        var answered = Call(2, "approval", "sandbox.run", """{"command":"pwd"}""");
        var third = Call(3, "approval", "sandbox.run", """{"command":"true"}""");
        Ready(calls: new WaitingPage([first, answered, third], null));
        var decision = (Guid id) => $"/api/spaces/{SpaceId}/tool-calls/{id}/decision";
        Server.Answer("POST", decision(first.Id), Summary(first.RunId));
        Server.Answer("POST", decision(third.Id), Summary(third.RunId));
        Server.Refuse("POST", decision(answered.Id), HttpStatusCode.Conflict, "This call is no longer waiting for an answer.");
        Server.Answer("GET", $"/api/spaces/{SpaceId}/threads/{answered.ThreadId}/tool-events", new List<RunEventResponse>
        {
            new(1, answered.RootRunId, RunEventTypes.ToolDenied, RunEventTypes.Write(new ToolDecided(answered.Id, Person.UserId)), DateTimeOffset.UnixEpoch),
        });
        var hold = Server.Hold("POST", decision(answered.Id));
        using var screen = Screen();
        await screen.Open();
        screen.Select(first.Id);
        screen.Select(answered.Id);
        screen.Select(third.Id);
        screen.BeginApprove();

        var confirming = screen.Confirm();
        await Eventually(() => Server.Addresses.Contains($"POST {decision(answered.Id)}"));
        Server.Addresses.Should().Contain($"POST {decision(first.Id)}");
        Server.Addresses.Should().NotContain($"POST {decision(third.Id)}");
        hold.TrySetResult();
        await confirming;

        screen.SelectedCount.Should().Be(0);
        screen.Waiting.Select(row => row.Decided).Should().Equal("Approved", "Denied", "Approved");
        screen.BulkResult.Should().Be("2 approved. 1 was already denied by Sam Sample.");
        Server.Addresses.Should().Contain(address => address.Contains($"/threads/{answered.ThreadId}/tool-events", StringComparison.Ordinal));
        screen.Waiting.Should().OnlyContain(row => row.CanApprove == false && row.Problem == null);
    }

    [Fact]
    public async Task New_runs_wait_behind_show_new_runs_and_a_listed_row_updates_in_place()
    {
        var older = Run(1, "running", "message", "First.");
        var kept = Run(2, "completed", "message", "Second.");
        var arrived = Run(3, "running", "message", "Third.");
        SignedIn();
        Server.Answer("GET", bots, (BotSummary[])[Bot()]);
        Server.Answer("GET", waiting, new WaitingPage([], null));
        Server.AnswerInTurn(
            "GET",
            runs,
            new RunPage([older, kept], null),
            new RunPage([arrived, kept, older with { Status = "completed" }], null));
        using var screen = Screen();
        await screen.Open();

        await screen.Refresh();

        screen.Runs.Select(row => row.Id).Should().Equal(older.Id, kept.Id);
        screen.Runs[0].Outcome.Should().Be("Finished");
        screen.NewRunCount.Should().Be(1);
        screen.NewRuns.Should().Be("Show 1 new run");
        ActivityWords.NewRuns(1).Should().Be(screen.NewRuns);

        await screen.ShowNewRuns();

        screen.Runs.Select(row => row.Id).Should().Equal(arrived.Id, older.Id, kept.Id);
        screen.NewRuns.Should().BeNull();
    }

    [Fact]
    public async Task Secret_and_takeover_rows_never_offer_approve()
    {
        var approval = Call(1, "approval", "sandbox.run", """{"command":"ls"}""");
        var takeover = Call(2, "takeover", "computer.handover", """{"reason":"sign in"}""");
        var secret = Call(3, "secret", "computer.ask_secret", """{"label":"Password"}""");
        Ready(calls: new WaitingPage([approval, takeover, secret], null));
        using var screen = Screen();
        await screen.Open();

        screen.Waiting.Select(row => (row.Kind, row.CanApprove, row.CanDeny, row.CanOpen)).Should().Equal(
            ("approval", true, true, false),
            ("takeover", false, false, true),
            ("secret", false, false, true));
        screen.Waiting.Single(row => row.Id == takeover.Id).Sentence
            .Should().Be("Sample bot asks you to take over its screen");
        screen.Select(takeover.Id);
        screen.Select(secret.Id);
        screen.SelectedCount.Should().Be(0);
        ActivityViewModel.OpenLabel.Should().Be("Open");
        ActivityViewModel.ApproveLabel.Should().Be("Approve");
        ActivityViewModel.DenyLabel.Should().Be("Deny");

        await screen.Approve(secret.Id);
        await screen.Approve(takeover.Id);
        screen.Open(approval.Id);

        Server.Requests.Should().NotContain(request => request.Method == "POST");
        Navigator.Current.Should().Be("/");
        screen.Open(takeover.Id);
        Navigator.Current.Should().Be(Addresses.Conversation(takeover.ThreadId));
        screen.Open(secret.Id);
        Navigator.Current.Should().Be(Addresses.Conversation(secret.ThreadId));
    }

    [Fact]
    public async Task Every_loaded_row_stays_reachable()
    {
        var first = Run(1, "completed", "message", "Newest.");
        var earlier = Run(2, "completed", "message", "Older.");
        var oldest = Call(3, "approval", "sandbox.run", """{"command":"ls"}""");
        var later = Call(4, "approval", "sandbox.run", """{"command":"pwd"}""");
        Ready(new RunPage([first], first.Id), new WaitingPage([oldest], "more-calls"));
        Server.Answer("GET", $"{runs}?after={first.Id}", new RunPage([earlier], null));
        Server.Answer("GET", $"{waiting}?after=more-calls", new WaitingPage([later], null));
        using var screen = Screen();
        await screen.Open();

        await screen.ShowEarlierRuns();
        await screen.ShowMoreWaiting();

        screen.Runs.Select(row => row.Id).Should().Equal(first.Id, earlier.Id);
        screen.Waiting.Select(row => row.Id).Should().Equal(oldest.Id, later.Id);
        (screen.RunWindow.Earlier + screen.RunWindow.Shown.Count + screen.RunWindow.Later).Should().Be(screen.Runs.Count);
        (screen.WaitingWindow.Earlier + screen.WaitingWindow.Shown.Count + screen.WaitingWindow.Later).Should().Be(screen.Waiting.Count);
        screen.RunWindow.Shown.Select(row => row.Id).Should().Contain(earlier.Id);
        screen.WaitingWindow.Shown.Select(row => row.Id).Should().Contain(later.Id);
        ActivityViewModel.ShowEarlierRunsLabel.Should().Be("Show earlier runs");
        var requests = Server.Addresses.Count;

        await screen.ShowEarlierRuns();
        await screen.ShowMoreWaiting();

        Server.Addresses.Should().HaveCount(requests);
    }

    [Fact]
    public async Task A_failed_load_names_the_failure_and_try_again_loads()
    {
        Ready();
        Server.Refuse("GET", runs, HttpStatusCode.BadRequest, "Outcome is not one this list filters by.");
        using var screen = Screen();

        await screen.Open();

        screen.State.Should().Be(ActivityState.Failed);
        screen.FailureWords.Should().Be("Drover could not load activity. Outcome is not one this list filters by.");
        ActivityViewModel.TryAgainLabel.Should().Be("Try again");
        screen.Runs.Should().BeEmpty();

        Server.Answer("GET", runs, new RunPage([], null));
        await screen.TryAgain();

        screen.State.Should().Be(ActivityState.Empty);
        screen.FailureWords.Should().BeNull();
    }

    [Fact]
    public async Task A_failed_decision_puts_the_servers_sentence_on_that_row()
    {
        var call = Call(1, "approval", "sandbox.run", """{"command":"ls"}""");
        Ready(calls: new WaitingPage([call], null));
        Server.Refuse(
            "POST",
            $"/api/spaces/{SpaceId}/tool-calls/{call.Id}/decision",
            HttpStatusCode.BadRequest,
            "That command is not one this bot can run.");
        using var screen = Screen();
        await screen.Open();

        await screen.Deny(call.Id);

        var row = screen.Waiting.Should().ContainSingle().Subject;
        row.Problem.Should().Be("That command is not one this bot can run.");
        row.Decided.Should().BeNull();
        row.CanApprove.Should().BeTrue();
        row.CanDeny.Should().BeTrue();
        Server.Requests.Should().Contain(request => request.Method == "POST" && request.Path.EndsWith("/decision", StringComparison.Ordinal));
    }

    [Fact]
    public async Task Loading_and_no_runs_are_said_in_words()
    {
        Ready();
        var release = Server.Hold("GET", runs);
        using var screen = Screen();
        var opening = screen.Open();

        await Eventually(() => screen.State == ActivityState.Loading);
        screen.State.Should().Be(ActivityState.Loading);
        ActivityViewModel.Loading.Should().Be("Loading activity.");
        release.TrySetResult();
        await opening;

        screen.State.Should().Be(ActivityState.Empty);
        ActivityViewModel.EmptyTitle.Should().Be("No runs yet");
        ActivityViewModel.EmptyLine.Should().Be("Runs appear here when a bot starts work.");
        screen.WaitingHeading.Should().BeNull();
    }

    #endregion

    #region Private Methods

    private ActivityViewModel Screen() => Make<ActivityViewModel>();

    private void Ready(RunPage? listed = null, WaitingPage? calls = null, params BotSummary[] bots)
    {
        SignedIn();
        Server.Answer("GET", ActivityViewModelTests.bots, bots.Length == 0 ? [Bot()] : bots);
        Server.Answer("GET", runs, listed ?? new RunPage([], null));
        Server.Answer("GET", waiting, calls ?? new WaitingPage([], null));
    }

    private static Guid Id(int number) => Guid.Parse($"0196f1a0-0000-7000-8000-00000000{number:0000}");

    private static BotSummary Bot(string name = "Sample bot", Guid? id = null, Guid? parent = null) =>
        new(id ?? botId, name, "sample", string.Empty, Guid.NewGuid(), "sample", "active", parent);

    private static RunRow Run(
        int number,
        string status,
        string started,
        string asked,
        Guid? bot = null,
        string? name = null,
        Guid? schedule = null,
        RunProblem? error = null) =>
        new(
            Id(number),
            Id(1000 + number),
            bot ?? botId,
            name ?? "Sample bot",
            status,
            null,
            error,
            started,
            schedule,
            asked,
            new DateTimeOffset(2026, 1, 5, 8, 0, 0, TimeSpan.Zero),
            status is "completed" or "failed" or "cancelled" ? new DateTimeOffset(2026, 1, 5, 8, 0, 48, TimeSpan.Zero) : null,
            false);

    private static WaitingOnCaller Call(int number, string kind, string tool, string arguments) =>
        new(
            Id(number),
            Id(2000 + number),
            Id(3000 + number),
            Id(4000 + number),
            botId,
            "Sample bot",
            tool,
            tool,
            arguments,
            kind,
            new DateTimeOffset(2026, 1, 5, 8, 0, 0, TimeSpan.Zero));

    private static BotScheduleResponse Schedule(Guid id, Guid bot, string cron, string trigger = "time") =>
        new(id, bot, Person.UserId, cron, "UTC", "Sample prompt", "main", true, null, Trigger: trigger);

    private static RunSummary Summary(Guid id) =>
        new(id, Id(9), botId, id, "running", null, null, 1, 1, new UsageTotals(0, 0, 0, 0), DateTimeOffset.UnixEpoch, null);

    #endregion
}
