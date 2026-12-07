namespace Drover.Presentation.ViewModels;

/// <summary>What the Routines screen shows: one of these at a time.</summary>
public enum RoutinesPageState
{
    Loading,
    Failed,
    Empty,
    Listed,
}

/// <summary>
/// One routine as the Routines screen lists it. <see cref="Time"/> is when it runs next in the person's own time zone,
/// or null for one that has no time to show. <see cref="Href"/> is the bot's Routines section, or null when the person
/// cannot open the editor. <see cref="CanTurnOff"/> is for the routines that run as a member. <see cref="Group"/> is the
/// day it is listed under, or the heading of the routines that are off.
/// </summary>
public sealed record RoutineListRow(
    Guid Id,
    string Group,
    string BotName,
    int Hue,
    string? Picture,
    string? Time,
    string Sentence,
    string? Cron,
    string Prompt,
    string Last,
    string? Note,
    string? Href,
    bool CanTurnOff,
    string? Problem)
{
    /// <summary>What a screen reader reads for the whole row, in the order a person reads it.</summary>
    public string Name => string.Join(", ", new[] { Time, BotName, Sentence, Prompt, Last }.Where(part => !string.IsNullOrEmpty(part)));
}

/// <summary>The routines that run next on one day, in the person's own time zone.</summary>
public sealed record RoutineDay(string Title, IReadOnlyList<RoutineListRow> Rows);

/// <summary>
/// What will run next in the space, and a way to the bot that runs it. An owner or admin sees every routine of every bot,
/// grouped by the day each runs next in their own time zone, with those that are off apart. A member sees the routines
/// that run as them, and can turn one off, which is all the server lets them do.
/// </summary>
public sealed partial class RoutinesPageViewModel(
    DroverApi api,
    SessionState session,
    ILogger<RoutinesPageViewModel> logger,
    TimeProvider? time = null) : ObservableObject
{
    #region Private Fields

    public const string Title = "Routines · DroverHand";

    public const string Heading = "Routines";

    public const string Job = "What the bots will do on their own, and when.";

    public const string Loading = "Loading the routines.";

    public const string LoadFailedTitle = "DroverHand could not load the routines";

    public const string TryAgain = "Try again";

    public const string EmptyTitle = "No routine yet";

    public const string EmptyCause = "A routine sends a bot a message on a schedule. Add one in a bot's settings, under Routines.";

    public const string EmptyAction = "Back to bots";

    public const string MemberEmptyTitle = "No routine runs as you";

    public const string MemberEmptyCause = "An owner or admin of the space sets routines up.";

    public const string MemberNote = "These routines run as you. You can turn one off.";

    public const string TurnedOffTitle = "Turned off";

    public const string NoNextRun = "No next run";

    public const string TurnOff = "Turn off";

    public const string ListName = "Routines";

    private readonly TimeProvider clock = time ?? TimeProvider.System;

    private readonly Dictionary<Guid, string> problems = [];

    private Dictionary<Guid, BotSummary> bots = [];

    private int loadGeneration;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(State), nameof(Days), nameof(Off), nameof(OffSummary))]
    private IReadOnlyList<BotScheduleResponse>? routines;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(State))]
    private string? loadProblem;

    [ObservableProperty]
    private string? announcement;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(OffSummary))]
    private Guid? nextPage;

    [ObservableProperty]
    private bool loadingMore;

    [ObservableProperty]
    private string? loadMoreProblem;

    #endregion

    #region Properties

    public RoutinesPageState State => (LoadProblem, Routines) switch
    {
        ({ }, _) => RoutinesPageState.Failed,
        (_, null) => RoutinesPageState.Loading,
        (_, { Count: 0 }) => RoutinesPageState.Empty,
        _ => RoutinesPageState.Listed,
    };

    /// <summary>Owners and admins see every routine of the space. Everyone else sees the ones that run as them.</summary>
    public bool SeesTheSpace => session.Space?.Role is "owner" or "admin";

    public string EmptyTitleWords => SeesTheSpace ? EmptyTitle : MemberEmptyTitle;

    public string EmptyCauseWords => SeesTheSpace ? EmptyCause : MemberEmptyCause;

    /// <summary>The routines that are on, grouped by the day each runs next, soonest first. One with no next run is last, alone.</summary>
    public IReadOnlyList<RoutineDay> Days
    {
        get
        {
            var local = clock.LocalTimeZone;
            var today = DateOnly.FromDateTime(TimeZoneInfo.ConvertTime(clock.GetUtcNow(), local).DateTime);
            var on = Ordered().Where(schedule => schedule.Enabled).ToList();
            List<RoutineDay> days = [];

            foreach (var day in on.Where(schedule => schedule.NextRunAt is not null).GroupBy(schedule => DayOf(schedule.NextRunAt!.Value, local)))
            {
                var title = DayTitle(day.Key, today);
                days.Add(new RoutineDay(title, [.. day.Select(schedule => Row(schedule, title))]));
            }

            if (on.Where(schedule => schedule.NextRunAt is null).ToList() is { Count: > 0 } unknown)
            {
                days.Add(new RoutineDay(NoNextRun, [.. unknown.Select(schedule => Row(schedule, NoNextRun))]));
            }

            return days;
        }
    }

    /// <summary>The routines that are off, which are not due at any time.</summary>
    public IReadOnlyList<RoutineListRow> Off => [.. Ordered().Where(schedule => !schedule.Enabled).Select(schedule => Row(schedule, TurnedOffTitle))];

    /// <summary>The routines that are on, in the order they run, each with the day it is listed under.</summary>
    public IReadOnlyList<RoutineListRow> Upcoming => [.. Days.SelectMany(day => day.Rows)];

    public ListWindow<RoutineListRow> UpcomingWindow { get; } = new(row => row.Id.ToString())
    {
        StartAtBeginning = true,
        Page = 30,
        Most = 60,
        Step = 15,
    };

    public string? OffSummary => NextPage is null ? Words.Count(Off.Count, "routine") : null;

    private Guid SpaceId => session.Space?.Id ?? throw new InvalidOperationException("A signed-in person always has a space.");

    #endregion

    #region Public Methods

    /// <summary>Runs when the screen opens.</summary>
    public async Task Open()
    {
        var ticket = loadGeneration;
        LoadProblem = null;

        try
        {
            if (await session.Load() is not null && ticket == loadGeneration)
            {
                await Load();
            }
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "A request to the server failed on the {Screen} screen", nameof(RoutinesPageViewModel));
            if (ticket == loadGeneration)
            {
                LoadProblem = Failures.Sentence(exception);
            }
        }
    }

    /// <summary>Reads the routines and the bots they belong to. A member is never asked for the space's whole list.</summary>
    public async Task Load()
    {
        var ticket = ++loadGeneration;
        LoadProblem = null;
        NextPage = null;
        LoadingMore = false;
        LoadMoreProblem = null;

        try
        {
            var spaceId = SpaceId;
            var page = SeesTheSpace ? await api.ListSpaceSchedules(spaceId) : null;
            var found = page?.Schedules ?? await api.ListMySchedules(spaceId);
            var named = await api.ListBots(spaceId);

            if (ticket != loadGeneration)
            {
                return;
            }

            bots = named.ToDictionary(bot => bot.Id);
            problems.Clear();
            NextPage = page?.Next;
            Routines = found;
            await LoadRemaining();
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            if (ticket != loadGeneration)
            {
                return;
            }

            logger.LogWarning(exception, "A request to the server failed on the {Screen} screen", nameof(RoutinesPageViewModel));
            LoadProblem = Failures.Sentence(exception);
        }
    }

    /// <summary>Reads the remaining pages in order, keeping the routines already read if a request fails.</summary>
    public async Task LoadRemaining()
    {
        if (LoadingMore || NextPage is null)
        {
            return;
        }

        var ticket = loadGeneration;
        LoadingMore = true;
        LoadMoreProblem = null;

        try
        {
            var spaceId = SpaceId;
            while (NextPage is { } after)
            {
                var page = await api.ListSpaceSchedules(spaceId, after);
                if (ticket != loadGeneration)
                {
                    return;
                }

                Routines = [.. page.Schedules.UnionBy(Routines ?? [], schedule => schedule.Id)];
                NextPage = page.Next;
            }
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "The next page of routines could not be read");
            if (ticket == loadGeneration)
            {
                LoadMoreProblem = Failures.Sentence(exception, "Try loading more routines again.");
            }
        }
        finally
        {
            if (ticket == loadGeneration)
            {
                LoadingMore = false;
            }
        }
    }

    /// <summary>Turns off a routine that runs as the person. The server refuses anyone else's.</summary>
    public async Task Stop(Guid scheduleId)
    {
        problems.Remove(scheduleId);

        try
        {
            var saved = await api.TurnOffMySchedule(SpaceId, scheduleId);
            Routines = [.. (Routines ?? []).Select(schedule => schedule.Id == saved.Id ? saved : schedule)];
            Announcement = $"Turned off: {RoutineWords.Sentence(saved)}.";
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "A request to the server failed on the {Screen} screen", nameof(RoutinesPageViewModel));
            problems[scheduleId] = Failures.Sentence(exception, "Check that the server is running.");
            OnPropertyChanged(nameof(Days));
            OnPropertyChanged(nameof(Off));
        }
    }

    /// <summary>Drops a load that is still in flight, so its answer cannot replace a later one.</summary>
    public void Leave() => loadGeneration++;

    #endregion

    #region Private Methods

    private static DateOnly DayOf(DateTimeOffset moment, TimeZoneInfo zone) => DateOnly.FromDateTime(TimeZoneInfo.ConvertTime(moment, zone).DateTime);

    private static string DayTitle(DateOnly day, DateOnly today) => (day.DayNumber - today.DayNumber) switch
    {
        0 => "Today",
        1 => "Tomorrow",
        _ => day.ToString("dddd d MMMM", CultureInfo.CurrentCulture),
    };

    /// <summary>The order the server gives, kept here so a routine turned off or changed moves to where it belongs.</summary>
    private IEnumerable<BotScheduleResponse> Ordered() =>
        (Routines ?? [])
            .OrderByDescending(schedule => schedule.Enabled)
            .ThenBy(schedule => schedule.NextRunAt is null)
            .ThenBy(schedule => schedule.NextRunAt)
            .ThenBy(schedule => schedule.Id);

    private RoutineListRow Row(BotScheduleResponse schedule, string group)
    {
        var local = clock.LocalTimeZone;
        bots.TryGetValue(schedule.BotId, out var bot);
        var name = bot?.Name ?? "A bot";
        var item = RoutineWords.Item(schedule, name);
        var last = RoutineWords.Outcome(item.LastRun, item.LastRun is { } ran ? RoutineWords.Moment(ran.When, local.Id) : string.Empty);
        var time = schedule.Enabled && schedule.NextRunAt is { } next
            ? TimeZoneInfo.ConvertTime(next, local).ToString("HH:mm", CultureInfo.InvariantCulture)
            : null;
        var note = (schedule.Enabled, bot?.Status) switch
        {
            (true, "paused") => $"Does not run while {name} is paused.",
            _ => null,
        };

        return new RoutineListRow(
            schedule.Id,
            group,
            name,
            BotIdentity.Hue(schedule.BotId),
            bot?.Avatar?.FileId is { } fileId ? api.FileAddress(SpaceId, fileId) : null,
            time,
            RoutineWords.Sentence(schedule),
            !RoutineWords.IsCalled(schedule) && RoutineWords.Describe(schedule.Cron) is null ? schedule.Cron : null,
            RoutineWords.FirstLine(schedule.Prompt),
            last,
            note,
            SeesTheSpace ? Addresses.BotRoutines(schedule.BotId) : null,
            !SeesTheSpace && schedule.Enabled,
            problems.GetValueOrDefault(schedule.Id));
    }

    #endregion
}
