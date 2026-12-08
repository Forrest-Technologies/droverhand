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
        var newestListed = Run(2, "running", "message", "Second.");
        var oldestListed = Run(1, "completed", "message", "First.");
        var arrived = Run(3, "running", "message", "Third.");
        SignedIn();
        Server.Answer("GET", bots, (BotSummary[])[Bot()]);
        Server.Answer("GET", waiting, new WaitingPage([], null));
        Server.AnswerInTurn(
            "GET",
            runs,
            new RunPage([newestListed, oldestListed], null),
            new RunPage([arrived, newestListed with { Status = "completed" }, oldestListed], null));
        using var screen = Screen();
        await screen.Open();

        await screen.Refresh();

        screen.Runs.Select(row => row.Id).Should().Equal(newestListed.Id, oldestListed.Id);
        screen.Runs[0].Outcome.Should().Be("Finished");
        screen.NewRunCount.Should().Be(1);
        screen.NewRuns.Should().Be("Show 1 new run");
        ActivityWords.NewRuns(1).Should().Be(screen.NewRuns);

        await screen.ShowNewRuns();

        screen.Runs.Select(row => row.Id).Should().Equal(arrived.Id, newestListed.Id, oldestListed.Id);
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

    [Fact]
    public async Task A_double_press_on_approve_sends_one_decision()
    {
        var call = Call(1, "approval", "sandbox.run", """{"command":"ls"}""");
        Ready(calls: new WaitingPage([call], null));
        var decision = Decision(call.Id);
        Server.Answer("POST", decision, Summary(call.RunId));
        var hold = Server.Hold("POST", decision);
        using var screen = Screen();
        await screen.Open();

        var first = screen.Approve(call.Id);
        await Eventually(() => Server.Addresses.Contains($"POST {decision}"));
        var row = screen.Waiting.Should().ContainSingle().Subject;
        row.CanApprove.Should().BeFalse("the call is being answered");
        row.CanDeny.Should().BeFalse("the call is being answered");

        var second = screen.Approve(call.Id);
        hold.TrySetResult();
        await first;
        await second;

        Server.Addresses.Count(address => address == $"POST {decision}").Should().Be(1);
        screen.Waiting.Should().ContainSingle().Which.Decided.Should().Be("Approved");
    }

    [Fact]
    public async Task A_single_answer_racing_a_bulk_confirm_sends_one_decision()
    {
        var single = Call(1, "approval", "sandbox.run", """{"command":"ls"}""");
        var other = Call(2, "approval", "sandbox.run", """{"command":"pwd"}""");
        Ready(calls: new WaitingPage([single, other], null));
        var singleDecision = Decision(single.Id);
        var otherDecision = Decision(other.Id);
        Server.Answer("POST", singleDecision, Summary(single.RunId));
        Server.Answer("POST", otherDecision, Summary(other.RunId));
        var hold = Server.Hold("POST", singleDecision);
        using var screen = Screen();
        await screen.Open();

        var approving = screen.Approve(single.Id);
        await Eventually(() => Server.Addresses.Contains($"POST {singleDecision}"));

        screen.Select(single.Id);
        screen.SelectedCount.Should().Be(0, "a call being answered cannot be selected");
        screen.Select(other.Id);
        screen.BeginApprove();
        screen.Confirmation!.Lines.Should().ContainSingle().Which.Id.Should().Be(other.Id);

        var confirming = screen.Confirm();
        hold.TrySetResult();
        await Task.WhenAll(approving, confirming);

        Server.Addresses.Count(address => address == $"POST {singleDecision}").Should().Be(1);
        Server.Addresses.Count(address => address == $"POST {otherDecision}").Should().Be(1);
    }

    [Fact]
    public async Task A_filter_change_during_a_bulk_answer_stops_and_reports_what_was_not_sent()
    {
        var first = Call(1, "approval", "sandbox.run", """{"command":"ls"}""");
        var second = Call(2, "approval", "sandbox.run", """{"command":"pwd"}""");
        var third = Call(3, "approval", "sandbox.run", """{"command":"true"}""");
        Ready(calls: new WaitingPage([first, second, third], null));
        Server.Answer("GET", $"{runs}?outcome=cancelled", new RunPage([], null));
        var firstDecision = Decision(first.Id);
        var secondDecision = Decision(second.Id);
        Server.Answer("POST", firstDecision, Summary(first.RunId));
        Server.Answer("POST", secondDecision, Summary(second.RunId));
        Server.Answer("POST", Decision(third.Id), Summary(third.RunId));
        var firstHold = Server.Hold("POST", firstDecision);
        var secondHold = Server.Hold("POST", secondDecision);
        using var screen = Screen();
        await screen.Open();

        screen.Select(first.Id);
        screen.Select(second.Id);
        screen.Select(third.Id);
        screen.BeginApprove();
        var confirming = screen.Confirm();
        await Eventually(() => Server.Addresses.Contains($"POST {firstDecision}"));
        firstHold.TrySetResult();
        await Eventually(() => Server.Addresses.Contains($"POST {secondDecision}"));

        await screen.ChooseOutcome("cancelled");
        secondHold.TrySetResult();
        await confirming;

        Server.Addresses.Count(address => address.StartsWith($"POST /api/spaces/{SpaceId}/tool-calls/", StringComparison.Ordinal))
            .Should().Be(2, "the third call is not sent after the filter changes");
        screen.BulkResult.Should().Be("1 approved. 2 were not sent.");
    }

    [Fact]
    public async Task A_failed_call_mid_bulk_still_sends_the_rest()
    {
        var first = Call(1, "approval", "sandbox.run", """{"command":"ls"}""");
        var second = Call(2, "approval", "sandbox.run", """{"command":"pwd"}""");
        var third = Call(3, "approval", "sandbox.run", """{"command":"true"}""");
        Ready(calls: new WaitingPage([first, second, third], null));
        Server.Answer("POST", Decision(first.Id), Summary(first.RunId));
        Server.Refuse("POST", Decision(second.Id), HttpStatusCode.BadRequest, "That call cannot be answered.");
        Server.Answer("POST", Decision(third.Id), Summary(third.RunId));
        using var screen = Screen();
        await screen.Open();
        screen.Select(first.Id);
        screen.Select(second.Id);
        screen.Select(third.Id);
        screen.BeginApprove();

        await screen.Confirm();

        Server.Addresses.Should().Contain($"POST {Decision(first.Id)}");
        Server.Addresses.Should().Contain($"POST {Decision(second.Id)}");
        Server.Addresses.Should().Contain($"POST {Decision(third.Id)}");
        screen.Waiting.Single(row => row.Id == second.Id).Problem.Should().Be("That call cannot be answered.");
        screen.Waiting.Single(row => row.Id == second.Id).CanApprove.Should().BeTrue();
        screen.BulkResult.Should().Be("2 approved.");
    }

    [Fact]
    public async Task A_refresh_in_flight_is_not_started_twice()
    {
        Ready();
        using var screen = Screen();
        await screen.Open();
        var hold = Server.Hold("GET", runs);

        var first = screen.Refresh();
        await Eventually(() => Server.Addresses.Count(address => address == $"GET {runs}") == 2);
        var second = screen.Refresh();

        second.IsCompleted.Should().BeTrue("a refresh already in flight is not started again");
        Server.Addresses.Count(address => address == $"GET {runs}").Should().Be(2);
        hold.TrySetResult();
        await first;
    }

    [Fact]
    public async Task Disposing_mid_load_publishes_nothing()
    {
        Ready();
        var release = Server.Hold("GET", runs);
        var screen = Screen();
        var opening = screen.Open();
        await Eventually(() => screen.State == ActivityState.Loading);
        var changes = 0;
        screen.PropertyChanged += (_, _) => changes++;
        screen.Dispose();
        release.TrySetResult();
        await opening;

        changes.Should().Be(0, "a disposed screen does not publish");
    }

    [Fact]
    public async Task A_decided_row_cannot_be_selected()
    {
        var call = Call(1, "approval", "sandbox.run", """{"command":"ls"}""");
        Ready(calls: new WaitingPage([call], null));
        Server.Answer("POST", Decision(call.Id), Summary(call.RunId));
        using var screen = Screen();
        await screen.Open();
        await screen.Approve(call.Id);
        screen.Waiting.Single().Decided.Should().Be("Approved");

        screen.Select(call.Id);

        screen.SelectedCount.Should().Be(0);
        screen.Selection.Should().BeNull();
        screen.Confirmation.Should().BeNull();
        screen.BeginApprove();
        screen.Confirmation.Should().BeNull();
    }

    [Fact]
    public async Task A_refresh_leaves_a_decided_waiting_row_and_appends_a_new_one()
    {
        var decided = Call(1, "approval", "sandbox.run", """{"command":"ls"}""");
        var kept = Call(2, "approval", "sandbox.run", """{"command":"pwd"}""");
        var arrived = Call(3, "approval", "sandbox.run", """{"command":"true"}""");
        SignedIn();
        Server.Answer("GET", bots, (BotSummary[])[Bot()]);
        Server.Answer("GET", runs, new RunPage([], null));
        Server.AnswerInTurn(
            "GET",
            waiting,
            new WaitingPage([decided, kept], null),
            new WaitingPage([kept, arrived], null));
        Server.Answer("POST", Decision(decided.Id), Summary(decided.RunId));
        using var screen = Screen();
        await screen.Open();
        await screen.Approve(decided.Id);
        screen.Select(kept.Id);

        await screen.Refresh();

        screen.Waiting.Select(row => row.Id).Should().Equal(kept.Id, arrived.Id);
        screen.SelectedCount.Should().Be(1, "a refresh does not drop a selection that is still waiting");
        screen.Waiting[0].CanApprove.Should().BeTrue();
    }

    [Fact]
    public async Task A_refresh_that_drops_a_selected_call_updates_the_confirmation()
    {
        var first = Call(1, "approval", "sandbox.run", """{"command":"ls"}""");
        var second = Call(2, "approval", "sandbox.run", """{"command":"pwd"}""");
        SignedIn();
        Server.Answer("GET", bots, (BotSummary[])[Bot()]);
        Server.Answer("GET", runs, new RunPage([], null));
        Server.AnswerInTurn(
            "GET",
            waiting,
            new WaitingPage([first, second], null),
            new WaitingPage([second], null));
        using var screen = Screen();
        await screen.Open();
        screen.Select(first.Id);
        screen.Select(second.Id);
        screen.BeginApprove();

        await screen.Refresh();

        screen.Confirmation!.Title.Should().Be("Approve 1 call?");
        screen.Confirmation.Lines.Should().ContainSingle().Which.Id.Should().Be(second.Id);
        screen.SelectedCount.Should().Be(1);
    }

    [Fact]
    public async Task Show_new_runs_after_dispose_changes_nothing()
    {
        var older = Run(1, "completed", "message", "Older.");
        var arrived = Run(2, "completed", "message", "Arrived.");
        SignedIn();
        Server.Answer("GET", bots, (BotSummary[])[Bot()]);
        Server.Answer("GET", waiting, new WaitingPage([], null));
        Server.AnswerInTurn(
            "GET",
            runs,
            new RunPage([older], null),
            new RunPage([arrived, older], null));
        var screen = Screen();
        await screen.Open();
        await screen.Refresh();
        screen.NewRunCount.Should().Be(1);
        var changes = 0;
        screen.PropertyChanged += (_, _) => changes++;

        screen.Dispose();
        await screen.ShowNewRuns();

        changes.Should().Be(0, "a disposed screen does not publish");
        screen.Runs.Should().ContainSingle().Which.Id.Should().Be(older.Id);
    }

    [Fact]
    public async Task A_later_waiting_page_clears_the_problem_from_the_failed_one()
    {
        var first = Call(1, "approval", "sandbox.run", """{"command":"ls"}""");
        var second = Call(2, "approval", "sandbox.run", """{"command":"pwd"}""");
        Ready(calls: new WaitingPage([first], "more-calls"));
        var later = $"{waiting}?after=more-calls";
        Server.Refuse("GET", later, HttpStatusCode.BadRequest, "The calls could not be read.");
        using var screen = Screen();
        await screen.Open();
        await screen.ShowMoreWaiting();
        screen.EarlierProblem.Should().Be("The calls could not be read.");

        Server.Answer("GET", later, new WaitingPage([second], null));
        await screen.ShowMoreWaiting();

        screen.EarlierProblem.Should().BeNull();
        screen.Waiting.Select(row => row.Id).Should().Equal(first.Id, second.Id);
    }

    [Fact]
    public async Task A_refresh_from_an_empty_list_keeps_the_cursor_for_older_runs()
    {
        var newest = Run(2, "completed", "message", "Newest.");
        var older = Run(1, "completed", "message", "Older.");
        SignedIn();
        Server.Answer("GET", bots, (BotSummary[])[Bot()]);
        Server.Answer("GET", waiting, new WaitingPage([], null));
        Server.AnswerInTurn(
            "GET",
            runs,
            new RunPage([], null),
            new RunPage([newest], newest.Id));
        Server.Answer("GET", $"{runs}?after={newest.Id}", new RunPage([older], null));
        using var screen = Screen();
        await screen.Open();
        screen.State.Should().Be(ActivityState.Empty);

        await screen.Refresh();
        screen.Runs.Should().ContainSingle().Which.Id.Should().Be(newest.Id);

        await screen.ShowEarlierRuns();

        screen.Runs.Select(row => row.Id).Should().Equal(newest.Id, older.Id);
        Server.Addresses.Should().Contain($"GET {runs}?after={newest.Id}");
    }

    [Fact]
    public async Task Held_runs_merge_in_id_order_newest_first()
    {
        var listed = Run(4, "completed", "message", "Listed.");
        var firstArrival = Run(6, "completed", "message", "First arrival.");
        var secondArrival = Run(7, "completed", "message", "Second arrival.");
        var olderArrival = Run(5, "completed", "message", "Older arrival.");
        SignedIn();
        Server.Answer("GET", bots, (BotSummary[])[Bot()]);
        Server.Answer("GET", waiting, new WaitingPage([], null));
        Server.AnswerInTurn(
            "GET",
            runs,
            new RunPage([listed], null),
            new RunPage([firstArrival, listed], null),
            new RunPage([secondArrival, olderArrival, listed], null));
        using var screen = Screen();
        await screen.Open();
        await screen.Refresh();
        screen.NewRunCount.Should().Be(1);

        await screen.Refresh();
        screen.NewRunCount.Should().Be(3);

        await screen.ShowNewRuns();

        screen.Runs.Select(row => row.Id).Should().Equal(
            secondArrival.Id,
            firstArrival.Id,
            olderArrival.Id,
            listed.Id);
    }

    [Fact]
    public async Task Past_most_the_window_steps_toward_newer_and_older_rows_for_both_lists()
    {
        RunRow[] runRows = [.. Enumerable.Range(1, 90).Select(number => Run(number, "completed", "message", $"Run {number}."))];
        WaitingOnCaller[] calls = [.. Enumerable.Range(100, 90).Select(number => Call(number, "approval", "sandbox.run", """{"command":"ls"}"""))];
        Ready(new RunPage(runRows, null), new WaitingPage(calls, null));
        using var screen = Screen();
        await screen.Open();

        for (var step = 0; step < 3; step++)
        {
            await screen.ShowEarlierRuns();
            await screen.ShowMoreWaiting();
        }

        var firstRun = runRows[0].Id;
        var firstCall = calls[0].Id;
        screen.RunWindow.Shown.Select(row => row.Id).Should().NotContain(firstRun);
        screen.WaitingWindow.Shown.Select(row => row.Id).Should().NotContain(firstCall);

        screen.ShowNewerRuns();
        screen.ShowNewerWaiting();

        screen.RunWindow.Shown.Select(row => row.Id).Should().Contain(firstRun);
        screen.WaitingWindow.Shown.Select(row => row.Id).Should().Contain(firstCall);
    }

    [Fact]
    public async Task An_unknown_waiting_kind_offers_no_decision_and_no_open()
    {
        var call = Call(1, "teleported", "sandbox.run", """{"command":"ls"}""");
        Ready(calls: new WaitingPage([call], null));
        using var screen = Screen();
        await screen.Open();

        var row = screen.Waiting.Should().ContainSingle().Subject;
        row.CanApprove.Should().BeFalse();
        row.CanDeny.Should().BeFalse();
        row.CanOpen.Should().BeFalse();
        screen.Select(call.Id);
        screen.SelectedCount.Should().Be(0);
        screen.Open(call.Id);
        Navigator.Current.Should().Be("/");
    }

    [Fact]
    public async Task A_filter_change_during_earlier_runs_leaves_paging_working()
    {
        var newest = Run(10, "completed", "message", "Newest.");
        var filtered = Run(1, "cancelled", "message", "Filtered.");
        var filteredOlder = Run(2, "cancelled", "message", "Filtered older.");
        SignedIn();
        Server.Answer("GET", bots, (BotSummary[])[Bot()]);
        Server.Answer("GET", waiting, new WaitingPage([], null));
        Server.AnswerInTurn(
            "GET",
            runs,
            new RunPage([newest], newest.Id),
            new RunPage([filtered], filtered.Id));
        Server.Answer("GET", $"{runs}?after={filtered.Id}&outcome=cancelled", new RunPage([filteredOlder], null));
        var hold = Server.Hold("GET", $"{runs}?after={newest.Id}", ignoreCancellation: true);
        using var screen = Screen();
        await screen.Open();

        var earlier = screen.ShowEarlierRuns();
        await Eventually(() => Server.Addresses.Contains($"GET {runs}?after={newest.Id}"));
        await screen.ChooseOutcome("cancelled");
        hold.TrySetResult();
        await earlier;

        screen.Runs.Should().ContainSingle().Which.Id.Should().Be(filtered.Id);
        await screen.ShowEarlierRuns();

        screen.Runs.Select(row => row.Id).Should().Equal(filtered.Id, filteredOlder.Id);
        Server.Addresses.Should().Contain($"GET {runs}?after={filtered.Id}&outcome=cancelled");
    }

    [Fact]
    public async Task A_filter_change_during_more_waiting_leaves_paging_working()
    {
        var first = Call(1, "approval", "sandbox.run", """{"command":"ls"}""");
        var second = Call(2, "approval", "sandbox.run", """{"command":"pwd"}""");
        var third = Call(3, "approval", "sandbox.run", """{"command":"true"}""");
        SignedIn();
        Server.Answer("GET", bots, (BotSummary[])[Bot()]);
        Server.Answer("GET", runs, new RunPage([], null));
        Server.Answer("GET", $"{runs}?outcome=cancelled", new RunPage([], null));
        Server.AnswerInTurn(
            "GET",
            waiting,
            new WaitingPage([first], "more"),
            new WaitingPage([second], "next"));
        Server.Answer("GET", $"{waiting}?after=next", new WaitingPage([third], null));
        var hold = Server.Hold("GET", $"{waiting}?after=more", ignoreCancellation: true);
        using var screen = Screen();
        await screen.Open();

        var more = screen.ShowMoreWaiting();
        await Eventually(() => Server.Addresses.Contains($"GET {waiting}?after=more"));
        await screen.ChooseOutcome("cancelled");
        hold.TrySetResult();
        await more;

        screen.Waiting.Should().ContainSingle().Which.Id.Should().Be(second.Id);
        await screen.ShowMoreWaiting();

        screen.Waiting.Select(row => row.Id).Should().Equal(second.Id, third.Id);
        Server.Addresses.Should().Contain($"GET {waiting}?after=next");
    }

    [Fact]
    public async Task An_old_generation_does_not_release_a_new_answer()
    {
        var call = Call(1, "approval", "sandbox.run", """{"command":"ls"}""");
        SignedIn();
        Server.Answer("GET", bots, (BotSummary[])[Bot()]);
        Server.Answer("GET", runs, new RunPage([], null));
        Server.Answer("GET", $"{runs}?outcome=cancelled", new RunPage([], null));
        Server.AnswerInTurn(
            "GET",
            waiting,
            new WaitingPage([call], null),
            new WaitingPage([call], null));
        var decision = Decision(call.Id);
        Server.Answer("POST", decision, Summary(call.RunId));
        var firstHold = Server.Hold("POST", decision, ignoreCancellation: true);
        using var screen = Screen();
        await screen.Open();

        var first = screen.Approve(call.Id);
        await Eventually(() => Server.Addresses.Count(address => address == $"POST {decision}") == 1);
        await screen.ChooseOutcome("cancelled");
        screen.Waiting.Should().ContainSingle(row => row.Id == call.Id);

        var secondHold = Server.Hold("POST", decision, ignoreCancellation: true);
        var second = screen.Approve(call.Id);
        await Eventually(() => Server.Addresses.Count(address => address == $"POST {decision}") == 2);

        firstHold.TrySetResult();
        await first;
        var third = screen.Approve(call.Id);
        Server.Addresses.Count(address => address == $"POST {decision}").Should()
            .Be(2, "the second answer is still in flight");

        secondHold.TrySetResult();
        await second;
        await third;
    }

    [Fact]
    public async Task A_refresh_keeps_a_page_two_call_and_the_cursor_when_waits_tie()
    {
        var first = Call(1, "approval", "sandbox.run", """{"command":"ls"}""");
        var second = Call(2, "approval", "sandbox.run", """{"command":"pwd"}""");
        var third = Call(3, "approval", "sandbox.run", """{"command":"true"}""");
        var fourth = Call(4, "approval", "sandbox.run", """{"command":"echo"}""");
        SignedIn();
        Server.Answer("GET", bots, (BotSummary[])[Bot()]);
        Server.Answer("GET", runs, new RunPage([], null));
        Server.AnswerInTurn(
            "GET",
            waiting,
            new WaitingPage([first, second], "cursor1"),
            new WaitingPage([first, second], "cursor1-new"));
        Server.Answer("GET", $"{waiting}?after=cursor1", new WaitingPage([third], "cursor2"));
        Server.Answer("GET", $"{waiting}?after=cursor2", new WaitingPage([fourth], null));
        using var screen = Screen();
        await screen.Open();
        await screen.ShowMoreWaiting();
        screen.Waiting.Select(row => row.Id).Should().Equal(first.Id, second.Id, third.Id);

        await screen.Refresh();

        screen.Waiting.Select(row => row.Id).Should().Equal(
            [first.Id, second.Id, third.Id],
            "a tied call after the first page is still waiting");
        await screen.ShowMoreWaiting();

        Server.Addresses.Should().Contain($"GET {waiting}?after=cursor2");
        screen.Waiting.Select(row => row.Id).Should().Equal(first.Id, second.Id, third.Id, fourth.Id);
    }

    [Fact]
    public async Task Three_selected_calls_answered_elsewhere_report_three()
    {
        var first = Call(1, "approval", "sandbox.run", """{"command":"ls"}""");
        var second = Call(2, "approval", "sandbox.run", """{"command":"pwd"}""");
        var third = Call(3, "approval", "sandbox.run", """{"command":"true"}""");
        SignedIn();
        Server.Answer("GET", bots, (BotSummary[])[Bot()]);
        Server.Answer("GET", runs, new RunPage([], null));
        Server.AnswerInTurn(
            "GET",
            waiting,
            new WaitingPage([first, second, third], null),
            new WaitingPage([], null));
        using var screen = Screen();
        await screen.Open();
        screen.Select(first.Id);
        screen.Select(second.Id);
        screen.Select(third.Id);
        screen.BeginApprove();

        await screen.Refresh();

        screen.Confirmation.Should().BeNull();
        screen.SelectedCount.Should().Be(0);
        screen.BulkResult.Should().Be("3 were already answered.");
    }

    [Fact]
    public async Task Show_new_runs_puts_an_older_held_run_below_the_listed_ones()
    {
        var newest = Run(10, "completed", "message", "Newest.");
        var next = Run(9, "completed", "message", "Next.");
        var older = Run(8, "completed", "message", "Older.");
        SignedIn();
        Server.Answer("GET", bots, (BotSummary[])[Bot()]);
        Server.Answer("GET", waiting, new WaitingPage([], null));
        Server.AnswerInTurn(
            "GET",
            runs,
            new RunPage([newest, next], null),
            new RunPage([newest, next, older], null));
        using var screen = Screen();
        await screen.Open();
        await screen.Refresh();
        screen.NewRunCount.Should().Be(1);

        await screen.ShowNewRuns();

        screen.Runs.Select(row => row.Id).Should().Equal(newest.Id, next.Id, older.Id);
    }

    [Fact]
    public async Task A_refresh_after_the_last_waiting_page_still_reaches_the_next_page()
    {
        var first = Call(1, "approval", "sandbox.run", """{"command":"ls"}""");
        var second = Call(2, "approval", "sandbox.run", """{"command":"pwd"}""");
        var third = Call(3, "approval", "sandbox.run", """{"command":"true"}""");
        var fourth = Call(4, "approval", "sandbox.run", """{"command":"echo"}""");
        var fifth = Call(5, "approval", "sandbox.run", """{"command":"date"}""");
        SignedIn();
        Server.Answer("GET", bots, (BotSummary[])[Bot()]);
        Server.Answer("GET", runs, new RunPage([], null));
        Server.AnswerInTurn(
            "GET",
            waiting,
            new WaitingPage([first, second], "one"),
            new WaitingPage([third, fourth], "two"));
        Server.Answer("GET", $"{waiting}?after=one", new WaitingPage([third], null));
        Server.Answer("GET", $"{waiting}?after=two", new WaitingPage([fifth], null));
        using var screen = Screen();
        await screen.Open();
        await screen.ShowMoreWaiting();
        screen.Waiting.Select(row => row.Id).Should().Equal(first.Id, second.Id, third.Id);

        await screen.Refresh();

        screen.Waiting.Select(row => row.Id).Should().Equal(third.Id, fourth.Id);
        screen.CanShowMoreWaiting.Should().BeTrue("the refreshed first page has a new cursor");
        await screen.ShowMoreWaiting();

        Server.Addresses.Should().Contain($"GET {waiting}?after=two");
        screen.Waiting.Select(row => row.Id).Should().Equal(third.Id, fourth.Id, fifth.Id);
    }

    [Fact]
    public async Task A_waiting_list_that_drains_and_refills_keeps_paging()
    {
        var first = Call(1, "approval", "sandbox.run", """{"command":"ls"}""");
        var second = Call(2, "approval", "sandbox.run", """{"command":"pwd"}""");
        var third = Call(3, "approval", "sandbox.run", """{"command":"true"}""");
        var fourth = Call(4, "approval", "sandbox.run", """{"command":"echo"}""");
        var fifth = Call(5, "approval", "sandbox.run", """{"command":"date"}""");
        var sixth = Call(6, "approval", "sandbox.run", """{"command":"whoami"}""");
        SignedIn();
        Server.Answer("GET", bots, (BotSummary[])[Bot()]);
        Server.Answer("GET", runs, new RunPage([], null));
        Server.AnswerInTurn(
            "GET",
            waiting,
            new WaitingPage([first, second], "one"),
            new WaitingPage([], null),
            new WaitingPage([fourth, fifth], "new"));
        Server.Answer("GET", $"{waiting}?after=one", new WaitingPage([third], null));
        Server.Answer("GET", $"{waiting}?after=new", new WaitingPage([sixth], null));
        using var screen = Screen();
        await screen.Open();
        await screen.ShowMoreWaiting();
        screen.Waiting.Select(row => row.Id).Should().Equal(first.Id, second.Id, third.Id);

        await screen.Refresh();
        screen.Waiting.Should().BeEmpty();

        await screen.Refresh();
        screen.Waiting.Select(row => row.Id).Should().Equal(fourth.Id, fifth.Id);
        screen.CanShowMoreWaiting.Should().BeTrue("the refilled first page has a cursor");
        await screen.ShowMoreWaiting();

        Server.Addresses.Should().Contain($"GET {waiting}?after=new");
        screen.Waiting.Select(row => row.Id).Should().Equal(fourth.Id, fifth.Id, sixth.Id);
    }

    [Fact]
    public async Task An_old_refresh_does_not_release_a_new_one()
    {
        var run = Run(1, "completed", "message", "Run.");
        SignedIn();
        Server.Answer("GET", bots, (BotSummary[])[Bot()]);
        Server.Answer("GET", waiting, new WaitingPage([], null));
        Server.Answer("GET", runs, new RunPage([run], null));
        Server.Answer("GET", $"{runs}?outcome=cancelled", new RunPage([], null));
        using var screen = Screen();
        await screen.Open();

        var oldHold = Server.Hold("GET", runs, ignoreCancellation: true);
        var oldRefresh = screen.Refresh();
        await Eventually(() => Server.Addresses.Count(address => address == $"GET {runs}") == 2);

        await screen.ChooseOutcome("cancelled");
        var filtered = $"{runs}?outcome=cancelled";
        var newHold = Server.Hold("GET", filtered, ignoreCancellation: true);
        var newRefresh = screen.Refresh();
        await Eventually(() => Server.Addresses.Count(address => address == $"GET {filtered}") == 2);

        oldHold.TrySetResult();
        await oldRefresh;
        var third = screen.Refresh();

        third.IsCompleted.Should().BeTrue("a refresh from the new generation is still in flight");
        Server.Addresses.Count(address => address == $"GET {filtered}").Should().Be(2);

        newHold.TrySetResult();
        await newRefresh;
    }

    [Fact]
    public async Task Clear_selection_is_refused_while_a_confirmation_is_open_or_an_answer_is_sending()
    {
        var call = Call(1, "approval", "sandbox.run", """{"command":"ls"}""");
        Ready(calls: new WaitingPage([call], null));
        Server.Answer("POST", Decision(call.Id), Summary(call.RunId));
        var hold = Server.Hold("POST", Decision(call.Id));
        using var screen = Screen();
        await screen.Open();
        screen.Select(call.Id);
        screen.BeginApprove();

        screen.ClearSelection();
        screen.SelectedCount.Should().Be(1, "a confirmation is open");
        screen.CancelConfirmation();

        var approving = screen.Approve(call.Id);
        await Eventually(() => Server.Addresses.Contains($"POST {Decision(call.Id)}"));
        screen.ClearSelection();
        screen.SelectedCount.Should().Be(1, "an answer is sending");

        hold.TrySetResult();
        await approving;
        screen.SelectedCount.Should().Be(0);
    }

    #endregion

    #region Private Methods

    private ActivityViewModel Screen() => Make<ActivityViewModel>();

    private static string Decision(Guid id) => $"/api/spaces/{SpaceId}/tool-calls/{id}/decision";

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
