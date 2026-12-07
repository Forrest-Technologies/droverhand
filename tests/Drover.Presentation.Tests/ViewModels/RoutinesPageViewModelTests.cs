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

    private static readonly string mine = $"/api/spaces/{SpaceId}/schedules/mine";

    private static readonly Guid botId = Guid.Parse("0196f1a0-0000-7000-8000-0000000000b1");

    // Ten March at 22:00 UTC is already eleven March in Tokyo.
    private static readonly DateTimeOffset now = new(2026, 3, 10, 22, 0, 0, TimeSpan.Zero);

    #endregion

    #region Public Methods

    [Fact]
    public async Task Routines_are_grouped_by_day_in_the_persons_zone()
    {
        Answer(schedules, At(1, "0 8 * * *", new DateTimeOffset(2026, 3, 10, 23, 30, 0, TimeSpan.Zero)), At(2, "0 1 * * *", new DateTimeOffset(2026, 3, 11, 16, 0, 0, TimeSpan.Zero)), At(3, "0 19 * * *", new DateTimeOffset(2026, 3, 12, 10, 0, 0, TimeSpan.Zero)));
        var screen = Page("Asia/Tokyo");

        await screen.Open();

        screen.State.Should().Be(RoutinesPageState.Listed);
        screen.Days.Select(day => day.Title).Should().Equal("Today", "Tomorrow");
        screen.Days[0].Rows.Select(row => row.Time).Should().Equal("08:30");
        screen.Days[1].Rows.Select(row => row.Time).Should().Equal("01:00", "19:00");
        screen.Days[1].Rows.Select(row => row.BotName).Should().OnlyContain(name => name == "Sample bot");
    }

    [Fact]
    public async Task Opening_the_space_list_reads_only_the_first_server_page()
    {
        SignedIn();
        Server.Answer("GET", $"/api/spaces/{SpaceId}/bots", (BotSummary[])[Bot()]);
        var first = At(1, "0 9 * * *", now.AddDays(1));
        var cursor = new ScheduleCursor(first.Id, first.Enabled, first.NextRunAt);
        Server.Answer("GET", schedules, new SchedulePage([first], cursor));
        var screen = Page("UTC");

        await screen.Open();

        screen.Upcoming.Select(row => row.Id).Should().Equal(first.Id);
        screen.HasMore.Should().BeTrue();
        Server.Addresses.Where(address => address.StartsWith($"GET {schedules}", StringComparison.Ordinal))
            .Should().Equal($"GET {schedules}");
    }

    [Fact]
    public async Task Loading_more_keeps_earlier_routines_and_retries_the_same_cursor()
    {
        var first = At(1, "0 9 * * *", now.AddMinutes(1));
        var last = At(2, "0 9 * * *", null, false);
        var cursor = new ScheduleCursor(first.Id, first.Enabled, first.NextRunAt);
        Answer(schedules, first);
        Server.Answer("GET", schedules, new SchedulePage([first], cursor));
        var screen = Page("UTC");
        await screen.Open();
        Server.Refuse("GET", schedules, HttpStatusCode.InternalServerError, "Sample failure.");

        await screen.LoadMore();

        screen.State.Should().Be(RoutinesPageState.Listed);
        screen.Upcoming.Select(row => row.Id).Should().Equal(first.Id);
        screen.HasMore.Should().BeTrue();
        screen.LoadMoreProblem.Should().NotBeNullOrEmpty();
        Server.Answer("GET", schedules, new SchedulePage([first, last], null));

        await screen.LoadMore();
        await screen.LoadMore();

        screen.Upcoming.Select(row => row.Id).Should().Equal(first.Id);
        screen.Off.Select(row => row.Id).Should().Equal(last.Id);
        screen.HasMore.Should().BeFalse();
        screen.LoadMoreProblem.Should().BeNull();
        var time = Uri.EscapeDataString(first.NextRunAt!.Value.ToString("O"));
        var continuation = $"GET {schedules}?afterId={first.Id}&afterEnabled=True&afterNextRunAt={time}";
        Server.Addresses.Where(address => address.StartsWith($"GET {schedules}", StringComparison.Ordinal))
            .Should().Equal($"GET {schedules}", continuation, continuation);
    }

    [Fact]
    public async Task The_first_page_shows_the_30_soonest_of_31_upcoming_routines()
    {
        var routines = Enumerable.Range(1, 31).Reverse()
            .Select(number => At(number, "0 9 * * *", now.AddMinutes(number)))
            .ToArray();
        Answer(schedules, routines);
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
    public async Task Turned_off_routines_come_last()
    {
        Answer(schedules, At(1, "0 9 * * *", null, false), At(2, "0 7 * * *", new DateTimeOffset(2026, 3, 11, 7, 0, 0, TimeSpan.Zero)), At(3, "0 6 * * *", null));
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
        Server.Refuse("GET", schedules, HttpStatusCode.InternalServerError, "Sample failure.");
        var screen = Page("UTC");

        await screen.Open();

        screen.State.Should().Be(RoutinesPageState.Failed);
        screen.LoadProblem.Should().NotBeNullOrEmpty();

        Server.Answer("GET", schedules, new SchedulePage([At(1, "0 9 * * *", now.AddDays(1))], null));
        await screen.Load();

        screen.State.Should().Be(RoutinesPageState.Listed);
        screen.LoadProblem.Should().BeNull();
    }

    [Fact]
    public async Task An_empty_space_says_how_to_add_a_routine()
    {
        Answer(schedules);
        var screen = Page("UTC");

        await screen.Open();

        screen.State.Should().Be(RoutinesPageState.Empty);
        screen.EmptyTitleWords.Should().Be(RoutinesPageViewModel.EmptyTitle);
        screen.EmptyCauseWords.Should().Contain("bot's settings").And.Contain("Routines");
    }

    [Fact]
    public async Task An_owner_opens_the_bot_editor_at_its_routines_from_a_row()
    {
        Answer(schedules, At(1, "0 9 * * *", now.AddDays(1)));
        var screen = Page("UTC");

        await screen.Open();

        screen.Upcoming.Single().Href.Should().Be(Addresses.BotRoutines(botId));
        screen.Upcoming.Single().CanTurnOff.Should().BeFalse();
    }

    [Fact]
    public async Task A_routine_started_by_a_call_has_no_time_and_says_so()
    {
        Answer(schedules, At(1, "0 9 * * *", now.AddDays(1)) with { Trigger = "call", NextRunAt = null, CallPath = "/api/calls/sample" });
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

        Server.Requests.Should().NotContain(request => request.Path == schedules, "a member is never asked for the space's whole list");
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

    private void Answer(string path, params BotScheduleResponse[] routines)
    {
        SignedIn();
        Server.Answer("GET", $"/api/spaces/{SpaceId}/bots", (BotSummary[])[Bot()]);
        Server.Answer("GET", path, new SchedulePage(routines, null));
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
