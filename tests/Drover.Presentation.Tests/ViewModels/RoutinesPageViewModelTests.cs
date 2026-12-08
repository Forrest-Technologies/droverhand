namespace Drover.Presentation.Tests.ViewModels;

/// <summary>
/// The routines screen against a stand-in server: the routines grouped by the day each runs in the person's own zone,
/// the ones that are off kept last, a failed load that can be tried again, an empty space that says how to add one,
/// and a member who reads and turns off only their own.
/// </summary>
public sealed class RoutinesPageViewModelTests : ViewModelTest
{
    #region Private Fields

    private static readonly string schedules = $"/api/spaces/{SpaceId}/schedules";

    private static readonly string page = $"{schedules}/page";

    private static readonly string mine = $"/api/spaces/{SpaceId}/schedules/mine";

    private static readonly Guid botId = Guid.Parse("0196f1a0-0000-7000-8000-0000000000b1");

    // Ten March at 22:00 UTC is already eleven March in Tokyo.
    private static readonly DateTimeOffset now = new(2026, 3, 10, 22, 0, 0, TimeSpan.Zero);

    #endregion

    #region Public Methods

    [Fact]
    public async Task Routines_are_grouped_by_day_in_the_persons_zone()
    {
        Answer(
            At(1, "0 8 * * *", new DateTimeOffset(2026, 3, 10, 23, 30, 0, TimeSpan.Zero)),
            At(2, "0 1 * * *", new DateTimeOffset(2026, 3, 11, 16, 0, 0, TimeSpan.Zero)),
            At(3, "0 19 * * *", new DateTimeOffset(2026, 3, 12, 10, 0, 0, TimeSpan.Zero)));
        var screen = Page("Asia/Tokyo");

        await screen.Open();

        screen.State.Should().Be(RoutinesPageState.Listed);
        screen.Days.Select(day => day.Title).Should().Equal("Today", "Tomorrow");
        screen.Days[0].Rows.Select(row => row.Time).Should().Equal("08:30");
        screen.Days[1].Rows.Select(row => row.Time).Should().Equal("01:00", "19:00");
        screen.Days[1].Rows.Select(row => row.BotName).Should().OnlyContain(name => name == "Sample bot");
    }

    [Fact]
    public async Task Earlier_rows_stay_visible_when_later_pages_arrive_and_counts_wait_for_the_end()
    {
        var laterRun = At(1, "0 9 * * *", now.AddMinutes(2));
        var firstOff = At(2, "0 9 * * *", null, false);
        var earlierRun = At(3, "0 8 * * *", now.AddMinutes(1));
        var secondOff = At(4, "0 9 * * *", null, false);
        Answer();
        Server.Answer("GET", page, new SchedulePage([laterRun, firstOff], firstOff.Id));
        Server.Answer("GET", $"{page}?after={firstOff.Id}", new SchedulePage([earlierRun], earlierRun.Id));
        var lastPage = $"{page}?after={earlierRun.Id}";
        Server.Answer("GET", lastPage, new SchedulePage([secondOff], null));
        var release = Server.Hold("GET", lastPage);
        var screen = Page("UTC");
        var reading = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        screen.PropertyChanged += (_, change) =>
        {
            if (change.PropertyName is nameof(screen.Routines)
                && screen.Routines?.Any(row => row.Id == earlierRun.Id) is true)
            {
                reading.TrySetResult();
            }
        };

        var opening = screen.Open();
        try
        {
            await reading.Task.WaitAsync(TimeSpan.FromSeconds(5), TestContext.Current.CancellationToken);
            screen.State.Should().Be(RoutinesPageState.Listed);
            screen.LoadingMore.Should().BeTrue();
            screen.Upcoming.Select(row => row.Id).Should().Equal(earlierRun.Id, laterRun.Id);
            screen.Off.Select(row => row.Id).Should().Equal(firstOff.Id);
            screen.OffSummary.Should().BeNull();
        }
        finally
        {
            release.TrySetResult();
            await opening;
        }

        screen.LoadingMore.Should().BeFalse();
        screen.Upcoming.Select(row => row.Id).Should().Equal(earlierRun.Id, laterRun.Id);
        screen.Off.Select(row => row.Id).Should().Equal(firstOff.Id, secondOff.Id);
        screen.OffSummary.Should().Be("2 routines");
        Server.Addresses.Where(address => address.StartsWith($"GET {schedules}", StringComparison.Ordinal))
            .Should().Equal($"GET {page}", $"GET {page}?after={firstOff.Id}", $"GET {lastPage}");
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task Switching_spaces_discards_the_in_flight_page_and_restarts(bool laterPage)
    {
        var first = At(1, "0 9 * * *", now.AddMinutes(1));
        var second = At(2, "0 9 * * *", now.AddMinutes(2));
        var oldContinuation = $"{page}?after={first.Id}";
        Answer();
        Server.Answer("GET", page, new SchedulePage([first], first.Id));
        Server.Answer("GET", oldContinuation, new SchedulePage([second], second.Id));
        var waiting = laterPage ? oldContinuation : page;
        var releaseOldPage = Server.Hold("GET", waiting, ignoreCancellation: true);

        var otherSpace = Guid.Parse("0196f1a0-0000-7000-8000-000000000010");
        var otherPage = $"/api/spaces/{otherSpace}/schedules/page";
        var fresh = At(3, "0 9 * * *", now.AddMinutes(3));
        var freshNext = At(4, "0 9 * * *", now.AddMinutes(4));
        var nextInOtherSpace = $"{otherPage}?after={fresh.Id}";
        Server.Answer("GET", "/api/session", Person with
        {
            Spaces = [.. Person.Spaces, new(otherSpace, "shared", "Other space", "other", "owner")],
        });
        Server.Answer("GET", $"/api/spaces/{otherSpace}/bots", (BotSummary[])[Bot() with { Name = "Other bot" }]);
        Server.Answer("GET", otherPage, new SchedulePage([fresh], fresh.Id));
        Server.Answer("GET", nextInOtherSpace, new SchedulePage([freshNext], null));
        var releaseNewPage = Server.Hold("GET", otherPage);
        var screen = Page("UTC");

        var opening = screen.Open();
        try
        {
            await Eventually(() => Server.Addresses.Contains($"GET {waiting}"));
            if (laterPage)
            {
                screen.Upcoming.Select(row => row.Id).Should().Equal(first.Id);
                screen.NextPage.Should().Be(first.Id);
            }

            Session.ChooseSpace(otherSpace);

            screen.Routines.Should().BeNull();
            screen.NextPage.Should().BeNull();
            await Eventually(() => Server.Addresses.Contains($"GET {otherPage}"));
            releaseNewPage.TrySetResult();
            await Eventually(() => screen.Routines?.Count == 2 && !screen.LoadingMore);

            releaseOldPage.TrySetResult();
            await opening;

            screen.Upcoming.Select(row => row.Id).Should().Equal(fresh.Id, freshNext.Id);
            screen.Upcoming.Select(row => row.BotName).Should().OnlyContain(name => name == "Other bot");
            screen.NextPage.Should().BeNull();
            Server.Addresses.Should().Contain($"GET {nextInOtherSpace}");
            Server.Addresses.Should().NotContain($"GET {otherPage}?after={first.Id}");
            Server.Addresses.Should().NotContain($"GET {page}?after={second.Id}");
            if (!laterPage)
            {
                Server.Addresses.Should().NotContain($"GET {oldContinuation}");
                Server.Addresses.Should().NotContain($"GET /api/spaces/{SpaceId}/bots");
            }
        }
        finally
        {
            releaseNewPage.TrySetResult();
            releaseOldPage.TrySetResult();
            screen.Leave();
            await opening;
        }
    }

    [Fact]
    public async Task Leaving_cancels_a_page_request_before_the_server_answers()
    {
        var first = At(1, "0 9 * * *", now.AddMinutes(1));
        var second = At(2, "0 9 * * *", now.AddMinutes(2));
        var continuation = $"{page}?after={first.Id}";
        Answer();
        Server.Answer("GET", page, new SchedulePage([first], first.Id));
        Server.Answer("GET", continuation, new SchedulePage([second], second.Id));
        var release = Server.Hold("GET", continuation);
        var screen = Page("UTC");

        var opening = screen.Open();
        try
        {
            await Eventually(() => Server.Addresses.Contains($"GET {continuation}"));

            screen.Leave();
            await opening.WaitAsync(TimeSpan.FromSeconds(5), TestContext.Current.CancellationToken);

            release.Task.IsCompleted.Should().BeFalse("the request completes through cancellation");
            screen.LoadingMore.Should().BeFalse();
            screen.LoadMoreProblem.Should().BeNull();
            screen.Upcoming.Should().NotContain(row => row.Id == second.Id);
            Server.Addresses.Should().NotContain($"GET {page}?after={second.Id}");
        }
        finally
        {
            release.TrySetResult();
            await opening;
        }
    }

    [Fact]
    public async Task A_later_failure_keeps_the_rows_and_retries_the_same_cursor()
    {
        var first = At(1, "0 9 * * *", null, false);
        var last = At(2, "0 9 * * *", now.AddMinutes(1));
        Answer();
        Server.Answer("GET", page, new SchedulePage([first], first.Id));
        var continuation = $"{page}?after={first.Id}";
        Server.Refuse("GET", continuation, HttpStatusCode.InternalServerError, "Sample failure.");
        var screen = Page("UTC");

        await screen.Open();

        screen.State.Should().Be(RoutinesPageState.Listed);
        screen.Off.Select(row => row.Id).Should().Equal(first.Id);
        screen.OffSummary.Should().BeNull();
        screen.LoadMoreProblem.Should().NotBeNullOrEmpty();
        Server.Answer("GET", continuation, new SchedulePage([last], null));

        await screen.LoadRemaining();

        screen.Upcoming.Select(row => row.Id).Should().Equal(last.Id);
        screen.Off.Select(row => row.Id).Should().Equal(first.Id);
        screen.OffSummary.Should().Be("1 routine");
        screen.LoadMoreProblem.Should().BeNull();
        Server.Addresses.Where(address => address.StartsWith($"GET {schedules}", StringComparison.Ordinal))
            .Should().Equal($"GET {page}", $"GET {continuation}", $"GET {continuation}");
    }

    [Fact]
    public async Task An_older_server_supplies_a_single_unpaged_list()
    {
        SignedIn();
        Server.Answer("GET", $"/api/spaces/{SpaceId}/bots", (BotSummary[])[Bot()]);
        var off = At(1, "0 9 * * *", null, false);
        BotScheduleResponse[] rows = [off];
        Server.Answer("GET", schedules, rows);
        var screen = Page("UTC");

        await screen.Open();

        screen.Off.Select(row => row.Id).Should().Equal(off.Id);
        screen.OffSummary.Should().Be("1 routine");
        Server.Addresses.Where(address => address.StartsWith($"GET {schedules}", StringComparison.Ordinal))
            .Should().Equal($"GET {page}", $"GET {schedules}");
    }

    [Fact]
    public async Task The_first_page_shows_the_30_soonest_of_31_upcoming_routines()
    {
        var routines = Enumerable.Range(1, 31).Reverse()
            .Select(number => At(number, "0 9 * * *", now.AddMinutes(number)))
            .ToArray();
        Answer(routines);
        var screen = Page("UTC");

        await screen.Open();
        var window = screen.UpcomingWindow;
        window.Show(screen.Upcoming);

        window.Shown.Select(row => row.Id).Should().Equal(Enumerable.Range(1, 30).Select(Id));
        (window.Earlier, window.Later).Should().Be((0, 1));
        window.ShowLater().Should().BeTrue();
        window.Shown[^1].Id.Should().Be(Id(31));
    }

    [Fact]
    public void An_upcoming_window_at_the_start_keeps_the_soonest_rows_as_more_pages_arrive()
    {
        var screen = Page("UTC");
        var routines = Enumerable.Range(1, 91)
            .Select(number => At(number, "0 9 * * *", now.AddMinutes(number)))
            .ToArray();
        var window = screen.UpcomingWindow;

        screen.Routines = routines[..30];
        window.Show(screen.Upcoming);
        screen.Routines = routines[..60];
        window.Show(screen.Upcoming);
        screen.Routines = routines;
        window.Show(screen.Upcoming);

        window.Shown.Select(row => row.Id).Should().Equal(routines[..30].Select(routine => routine.Id));
        window.Earlier.Should().Be(0);
        window.Later.Should().Be(61);
    }

    [Fact]
    public async Task Turned_off_routines_come_last()
    {
        Answer(
            At(1, "0 9 * * *", null, false),
            At(2, "0 7 * * *", new DateTimeOffset(2026, 3, 11, 7, 0, 0, TimeSpan.Zero)),
            At(3, "0 6 * * *", null));
        var screen = Page("UTC");

        await screen.Open();

        screen.Days.Select(day => day.Title).Should().Equal("Tomorrow", "No next run");
        screen.Off.Should().ContainSingle().Which.Group.Should().Be("Turned off");
        screen.Upcoming.Select(row => row.Id).Should().Equal(Id(2), Id(3));
        screen.OffSummary.Should().Be("1 routine");
    }

    [Fact]
    public async Task A_failed_load_can_be_tried_again()
    {
        SignedIn();
        Server.Answer("GET", $"/api/spaces/{SpaceId}/bots", (BotSummary[])[Bot()]);
        Server.Refuse("GET", page, HttpStatusCode.InternalServerError, "Sample failure.");
        var screen = Page("UTC");

        await screen.Open();

        screen.State.Should().Be(RoutinesPageState.Failed);
        screen.LoadProblem.Should().NotBeNullOrEmpty();
        Server.Requests.Should().NotContain(request => request.Path == schedules);

        Server.Answer("GET", page, new SchedulePage([At(1, "0 9 * * *", now.AddDays(1))], null));
        await screen.Load();

        screen.State.Should().Be(RoutinesPageState.Listed);
        screen.LoadProblem.Should().BeNull();
    }

    [Fact]
    public async Task An_empty_space_says_how_to_add_a_routine()
    {
        Answer();
        var screen = Page("UTC");

        await screen.Open();

        screen.State.Should().Be(RoutinesPageState.Empty);
        screen.EmptyTitleWords.Should().Be(RoutinesPageViewModel.EmptyTitle);
        screen.EmptyCauseWords.Should().Contain("bot's settings").And.Contain("Routines");
    }

    [Fact]
    public async Task An_owner_opens_the_bot_editor_at_its_routines_from_a_row()
    {
        Answer(At(1, "0 9 * * *", now.AddDays(1)));
        var screen = Page("UTC");

        await screen.Open();

        screen.Upcoming.Single().Href.Should().Be(Addresses.BotRoutines(botId));
        screen.Upcoming.Single().CanTurnOff.Should().BeFalse();
    }

    [Fact]
    public async Task A_routine_started_by_a_call_has_no_time_and_says_so()
    {
        Answer(At(1, "0 9 * * *", null) with { Trigger = "call", CallPath = "/api/calls/sample" });
        var screen = Page("UTC");

        await screen.Open();

        var row = screen.Upcoming.Single();
        row.Group.Should().Be(RoutinesPageViewModel.NoNextRun);
        row.Time.Should().BeNull();
        row.Sentence.Should().Be(RoutineWords.CalledSentence);
        row.Cron.Should().BeNull("a call routine has no expression to show");
    }

    [Fact]
    public async Task A_member_lists_only_their_own_routines_and_can_turn_one_off()
    {
        Server.Answer("GET", "/api/session", Person with { Spaces = [Person.Spaces[0] with { Role = "member" }] });
        Server.Answer("GET", $"/api/spaces/{SpaceId}/bots", (BotSummary[])[Bot()]);
        var routine = At(1, "0 9 * * *", now.AddDays(1));
        Server.Answer("GET", mine, (List<BotScheduleResponse>)[routine]);
        Server.Answer("POST", $"{mine}/{routine.Id}/turn-off", routine with { Enabled = false, NextRunAt = null });
        var screen = Page("UTC");

        await screen.Open();

        Server.Requests.Should().NotContain(request => request.Path == schedules || request.Path == page,
            "a member is never asked for the space's whole list");
        screen.SeesTheSpace.Should().BeFalse();
        screen.Upcoming.Single().Href.Should().BeNull("a member has no bot editor to open");
        screen.Upcoming.Single().CanTurnOff.Should().BeTrue();

        await screen.Stop(routine.Id);

        screen.Upcoming.Should().BeEmpty();
        screen.Off.Should().ContainSingle();
        screen.Announcement.Should().StartWith("Turned off");
    }

    [Fact]
    public async Task A_member_without_routines_is_told_who_sets_them_up()
    {
        Server.Answer("GET", "/api/session", Person with { Spaces = [Person.Spaces[0] with { Role = "member" }] });
        Server.Answer("GET", $"/api/spaces/{SpaceId}/bots", (BotSummary[])[Bot()]);
        Server.Answer("GET", mine, (List<BotScheduleResponse>)[]);
        var screen = Page("UTC");

        await screen.Open();

        screen.State.Should().Be(RoutinesPageState.Empty);
        screen.EmptyCauseWords.Should().Be(RoutinesPageViewModel.MemberEmptyCause);
    }

    #endregion

    #region Private Methods

    private static Guid Id(int number) => Guid.Parse($"0196f1a0-0000-7000-8000-0000000001{number:00}");

    private static BotSummary Bot() =>
        new(botId, "Sample bot", "sample-bot", string.Empty, Guid.NewGuid(), "sample-large", "active");

    private static BotScheduleResponse At(int number, string cron, DateTimeOffset? next, bool enabled = true) =>
        new(Id(number), botId, Person.UserId, cron, "UTC", "Sample prompt", "new_thread", enabled, next);

    private void Answer(params BotScheduleResponse[] routines)
    {
        SignedIn();
        Server.Answer("GET", $"/api/spaces/{SpaceId}/bots", (BotSummary[])[Bot()]);
        Server.Answer("GET", page, new SchedulePage(routines, null));
    }

    private RoutinesPageViewModel Page(string zone) =>
        new(Server.CreateApi(), Session, NullLogger<RoutinesPageViewModel>.Instance, new Clock(now, zone));

    #endregion

    #region Types

    private sealed class Clock(DateTimeOffset moment, string zone) : TimeProvider
    {
        #region Properties

        public override TimeZoneInfo LocalTimeZone { get; } = TimeZoneInfo.FindSystemTimeZoneById(zone);

        #endregion

        #region Overrides

        public override DateTimeOffset GetUtcNow() => moment;

        #endregion
    }

    #endregion
}
