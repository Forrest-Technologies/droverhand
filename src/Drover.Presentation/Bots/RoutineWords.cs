namespace Drover.Ui.Bots;

/// <summary>How a routine repeats, as the editor offers it. Each choice shows only its own fields.</summary>
public enum RoutineRhythm
{
    EveryDay,
    Weekdays,
    ChosenDays,
    DayOfMonth,
    EveryHours,
    Custom,
}

/// <summary>How a routine's last run went, as far as the person reading may know.</summary>
public enum RoutineOutcome
{
    Finished,
    Silent,
    Failed,
    DidNotRun,

    /// <summary>Its run is queued or working.</summary>
    UnderWay,

    /// <summary>Its run waits for a person to answer it, in its conversation.</summary>
    WaitingForPerson,

    /// <summary>Its run was stopped before it finished.</summary>
    Stopped,

    /// <summary>Its conversation was busy, so its message waits for the reply under way there.</summary>
    WaitingForReply,

    /// <summary>It ran in another person's private conversation, so how it went is theirs to read.</summary>
    Private,
}

/// <summary>
/// When a routine runs, as the editor's fields hold it. <see cref="Days"/> is read for chosen days,
/// <see cref="DayOfMonth"/> for a day of the month, <see cref="Hours"/> for every N hours, and <see cref="Cron"/>
/// for a custom expression. <see cref="Time"/> is the time of day, or the minute past the hour for every N hours.
/// </summary>
public sealed record RoutineWhen(
    RoutineRhythm Rhythm,
    TimeOnly Time,
    ImmutableSortedSet<DayOfWeek> Days,
    int DayOfMonth,
    int Hours,
    string Cron)
{
    /// <summary>What a new routine starts as: every weekday at nine.</summary>
    public static RoutineWhen Start { get; } =
        new(RoutineRhythm.Weekdays, new TimeOnly(9, 0), [DayOfWeek.Monday], 1, 4, string.Empty);
}

/// <summary>A routine's last run: when, how it ended, why when it did not finish, and where to read it.</summary>
public sealed record RoutineLastRun(DateTimeOffset When, RoutineOutcome Outcome, string? Reason, string? ConversationHref);

/// <summary>
/// The calls a routine started by a call took on one day (UTC), and how many of them were refused.
/// </summary>
public sealed record RoutineCallCounts(string Path, DateOnly? Day, int Count, int Refused);

/// <summary>
/// One routine as the Routines section lists it. <see cref="Calls"/> is set for a routine started by a call from
/// another system, which has no time and no time zone.
/// </summary>
public sealed record RoutineItem(
    Guid Id,
    string Prompt,
    string Cron,
    string TimeZone,
    bool Enabled,
    DateTimeOffset? NextRun,
    RoutineLastRun? LastRun,
    RoutineCallCounts? Calls = null);

/// <summary>
/// Routines in words. The editor builds a cron expression from a rhythm and reads any expression it could have
/// built back as a sentence. An expression it could not have built has no sentence here: the server says whether
/// it is valid, and the screen shows it as the expression it is.
/// </summary>
public static class RoutineWords
{
    #region Private Fields

    private static readonly DayOfWeek[] week =
    [
        DayOfWeek.Monday, DayOfWeek.Tuesday, DayOfWeek.Wednesday, DayOfWeek.Thursday, DayOfWeek.Friday,
        DayOfWeek.Saturday, DayOfWeek.Sunday,
    ];

    // Cron's */N restarts at midnight, so only a step that divides 24 repeats evenly all day.
    private static readonly int[] evenHours = [1, 2, 3, 4, 6, 8, 12];

    #endregion

    #region Properties

    /// <summary>The steps "every N hours" offers: the ones that divide the day, so the gaps stay equal.</summary>
    public static IReadOnlyList<int> EvenHours => evenHours;

    /// <summary>The last day of the month a routine may name: every month has it.</summary>
    public const int LastDayEveryMonthHas = 28;

    /// <summary>The days of the week in the order the editor lists them, Monday first.</summary>
    public static IReadOnlyList<DayOfWeek> Week => week;

    /// <summary>The sentence a routine started by a call is listed and read out as.</summary>
    public const string CalledSentence = "When called from another system";

    #endregion

    #region Public Methods

    /// <summary>The cron expression for what the fields hold, or null when they do not make one.</summary>
    public static string? Cron(RoutineWhen when) => when.Rhythm switch
    {
        RoutineRhythm.EveryDay => $"{when.Time.Minute} {when.Time.Hour} * * *",
        RoutineRhythm.Weekdays => $"{when.Time.Minute} {when.Time.Hour} * * 1-5",
        RoutineRhythm.ChosenDays when when.Days.Count > 0 =>
            $"{when.Time.Minute} {when.Time.Hour} * * {string.Join(',', when.Days.Select(day => (int)day).Order())}",
        RoutineRhythm.DayOfMonth when when.DayOfMonth is >= 1 and <= LastDayEveryMonthHas =>
            $"{when.Time.Minute} {when.Time.Hour} {when.DayOfMonth} * *",
        RoutineRhythm.EveryHours when evenHours.Contains(when.Hours) => $"{when.Time.Minute} */{when.Hours} * * *",
        RoutineRhythm.Custom when !string.IsNullOrWhiteSpace(when.Cron) => when.Cron.Trim(),
        _ => null,
    };

    /// <summary>The fields for a cron expression. One the editor could not have built reads as custom.</summary>
    public static RoutineWhen Read(string cron)
    {
        var custom = RoutineWhen.Start with { Rhythm = RoutineRhythm.Custom, Cron = cron.Trim() };
        if (cron.Split(' ', StringSplitOptions.RemoveEmptyEntries) is not [var minuteText, var hourText, var dayText, "*", var weekText]
            || !Number(minuteText, 0, 59, out var minute))
        {
            return custom;
        }

        if (hourText.StartsWith("*/", StringComparison.Ordinal))
        {
            return (dayText, weekText) is ("*", "*") && Number(hourText[2..], 1, 23, out var hours) && evenHours.Contains(hours)
                ? custom with { Rhythm = RoutineRhythm.EveryHours, Time = new TimeOnly(0, minute), Hours = hours }
                : custom;
        }

        if (!Number(hourText, 0, 23, out var hour))
        {
            return custom;
        }

        var timed = custom with { Time = new TimeOnly(hour, minute) };
        return (dayText, weekText) switch
        {
            ("*", "*") => timed with { Rhythm = RoutineRhythm.EveryDay },
            ("*", "1-5") => timed with { Rhythm = RoutineRhythm.Weekdays },
            ("*", _) when ReadDays(weekText) is { } days => timed with { Rhythm = RoutineRhythm.ChosenDays, Days = days },
            (_, "*") when Number(dayText, 1, LastDayEveryMonthHas, out var dayOfMonth) =>
                timed with { Rhythm = RoutineRhythm.DayOfMonth, DayOfMonth = dayOfMonth },
            _ => custom,
        };
    }

    /// <summary>
    /// When a routine runs, as a sentence without its time zone: "Every weekday at 08:00". Null for an expression
    /// the editor could not have built.
    /// </summary>
    public static string? Describe(string cron)
    {
        var when = Read(cron);
        var time = when.Time.ToString("HH:mm", CultureInfo.InvariantCulture);
        return when.Rhythm switch
        {
            RoutineRhythm.EveryDay => $"Every day at {time}",
            RoutineRhythm.Weekdays => $"Every weekday at {time}",
            RoutineRhythm.ChosenDays => $"Every {Words.List(DayNames(when.Days))} at {time}",
            RoutineRhythm.DayOfMonth => $"On the {Words.Ordinal(when.DayOfMonth)} of every month at {time}",
            RoutineRhythm.EveryHours when when.Hours is 1 => $"Every hour{Past(when.Time.Minute)}",
            RoutineRhythm.EveryHours => $"Every {when.Hours} hours{Past(when.Time.Minute)}",
            _ => null,
        };
    }

    /// <summary>
    /// The whole sentence a routine is listed and read out as: "Every weekday at 08:00, Berlin time". A custom
    /// expression reads "On a custom schedule, Berlin time", and the screen shows the expression beside it.
    /// </summary>
    public static string Sentence(string cron, string timeZone) =>
        $"{Describe(cron) ?? "On a custom schedule"}, {Zone(timeZone)}";

    /// <summary>A routine's sentence: what starts it, a time or a call from another system.</summary>
    public static string Sentence(BotScheduleResponse schedule) =>
        IsCalled(schedule) ? CalledSentence : Sentence(schedule.Cron, schedule.TimeZone);

    /// <summary>True for a routine started by a call from another system rather than at a time.</summary>
    public static bool IsCalled(BotScheduleResponse schedule) => schedule.Trigger == "call";

    /// <summary>
    /// The calls line of a routine started by a call: "12 calls today, 2 refused". Null when it took none today
    /// (UTC), since the counts start again each day.
    /// </summary>
    public static string? CallCounts(RoutineCallCounts? calls, DateOnly today) => calls switch
    {
        { Count: > 0, Refused: > 0 } when calls.Day == today => $"{Words.Count(calls.Count, "call")} today, {calls.Refused} refused",
        { Count: > 0 } when calls.Day == today => $"{Words.Count(calls.Count, "call")} today",
        _ => null,
    };

    /// <summary>
    /// How another system calls the routine, as a command to copy. The secret stands as a variable, since it is shown
    /// once and never again.
    /// </summary>
    public static string HowToCall(string address) =>
        $$"""
        curl -X POST "{{address}}" \
          -H "X-Drover-Secret: $DROVER_ROUTINE_SECRET" \
          -H "Content-Type: application/json" \
          --data '{"text":"What happened"}'
        """;

    /// <summary>A time zone as a person says it: "Europe/Berlin" is "Berlin time".</summary>
    public static string Zone(string timeZone) => timeZone switch
    {
        "" or "UTC" or "Etc/UTC" or "Z" => "UTC",
        _ => $"{timeZone[(timeZone.LastIndexOf('/') + 1)..].Replace('_', ' ')} time",
    };

    /// <summary>How the last run went, given the moment already in words: "Ran today at 08:00 and finished".</summary>
    public static string Outcome(RoutineLastRun? last, string moment) => last switch
    {
        null => "Has not run yet",
        { Outcome: RoutineOutcome.Silent } => $"Ran {moment} and finished quietly",
        { Outcome: RoutineOutcome.Finished } => $"Ran {moment} and finished",
        { Outcome: RoutineOutcome.UnderWay } => $"Started {moment} and is still under way",
        { Outcome: RoutineOutcome.WaitingForPerson } => $"Started {moment} and waits for an answer in its conversation",
        { Outcome: RoutineOutcome.Stopped } => $"Started {moment} and was stopped before it finished",
        { Outcome: RoutineOutcome.WaitingForReply } => $"Sent {moment}, and waits for the reply under way in its conversation",
        { Outcome: RoutineOutcome.Private } => $"Started {moment}, in the private conversation of the person who made it",
        { Outcome: RoutineOutcome.Failed, Reason: { Length: > 0 } reason } => $"Failed {moment}: {reason}",
        { Outcome: RoutineOutcome.Failed } => $"Failed {moment}",
        { Reason: { Length: > 0 } reason } => $"Did not run {moment}: {reason}",
        _ => $"Did not run {moment}",
    };

    /// <summary>
    /// A moment in a routine's own time zone, short enough for one line, so it agrees with the routine's sentence,
    /// which names that zone. A zone this device does not know gives the time in UTC, saying so.
    /// </summary>
    public static string Moment(DateTimeOffset moment, string timeZone) =>
        TimeZoneInfo.TryFindSystemTimeZoneById(timeZone.Trim(), out var zone)
            ? TimeZoneInfo.ConvertTime(moment, zone).ToString("ddd d MMM, HH:mm", CultureInfo.CurrentCulture)
            : $"{moment.ToUniversalTime().ToString("ddd d MMM, HH:mm", CultureInfo.CurrentCulture)} UTC";

    /// <summary>The closed section's one line: "No routines", "1 routine", "3 routines, 1 off".</summary>
    public static string Summary(IReadOnlyCollection<RoutineItem> routines)
    {
        var off = routines.Count(routine => !routine.Enabled);
        return (routines.Count, off) switch
        {
            (0, _) => "No routines",
            (var count, 0) => Words.Count(count, "routine"),
            (var count, _) => $"{Words.Count(count, "routine")}, {off} off",
        };
    }

    /// <summary>
    /// A routine as the server holds it, for the Routines section. The last run links to its conversation only when
    /// the server gave it, which it does only to someone who can read that conversation.
    /// </summary>
    public static RoutineItem Item(BotScheduleResponse schedule, string botName) =>
        new(schedule.Id, schedule.Prompt, schedule.Cron, schedule.TimeZone, schedule.Enabled, schedule.NextRunAt, LastRun(schedule, botName))
        {
            Calls = IsCalled(schedule)
                ? new RoutineCallCounts(schedule.CallPath ?? string.Empty, schedule.CallsDay, schedule.CallsToday, schedule.CallsRefusedToday)
                : null,
        };

    /// <summary>The first line of a prompt, for a row that has room for one.</summary>
    public static string FirstLine(string prompt) =>
        prompt.Split('\n', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries).FirstOrDefault() ?? string.Empty;

    /// <summary>
    /// What a bot's proposed routine would do, as the named facts an approval card shows. The prompt is given
    /// whole: it may repeat text the bot read somewhere, and a person approves every word of it.
    /// </summary>
    public static IReadOnlyList<ToolFact> Proposal(string cron, string timeZone, string prompt, RoutineItem? before = null)
    {
        List<ToolFact> facts = [];
        if (before is not null)
        {
            facts.Add(new("When, now", Sentence(before.Cron, before.TimeZone)));
            facts.Add(new("What it is sent, now", before.Prompt));
        }

        facts.Add(new(before is null ? "When" : "When, after the change", Sentence(cron, timeZone)));
        facts.Add(new(before is null ? "What it is sent" : "What it is sent, after the change", prompt));
        return facts;
    }

    #endregion

    #region Private Methods

    private static RoutineLastRun? LastRun(BotScheduleResponse schedule, string botName)
    {
        if (schedule.LastRunAt is not { } when)
        {
            return null;
        }

        var href = schedule.LastThreadId is { } threadId ? Addresses.Conversation(threadId) : null;
        return schedule.LastOutcome switch
        {
            "silent" => new(when, RoutineOutcome.Silent, null, null),
            "completed" => new(when, RoutineOutcome.Finished, null, href),
            "failed" => new(when, RoutineOutcome.Failed, schedule.LastReason, href),
            "cancelled" => new(when, RoutineOutcome.Stopped, null, href),
            "queued" or "running" => new(when, RoutineOutcome.UnderWay, null, href),
            "waiting" => new(when, RoutineOutcome.WaitingForPerson, null, href),
            "waiting_for_reply" => new(when, RoutineOutcome.WaitingForReply, null, null),
            "started" => new(when, RoutineOutcome.Private, null, null),
            "bot_paused" => new(when, RoutineOutcome.DidNotRun, $"{botName} was paused", null),
            "bot_removed" => new(when, RoutineOutcome.DidNotRun, $"{botName} was removed", null),
            "owner_left" => new(when, RoutineOutcome.DidNotRun, "the person who made it left the space, so it was turned off", null),
            "send_failed" => new(when, RoutineOutcome.DidNotRun, "the server could not send it, and will try again", null),
            "still_waiting" => new(when, RoutineOutcome.DidNotRun, "its earlier message still waits for the reply under way in its conversation", null),
            "time_zone_unknown" => new(when, RoutineOutcome.DidNotRun, "this server does not know its time zone. Choose its time zone again", null),
            "no_future_time" => new(when, RoutineOutcome.DidNotRun, "it has no time left to run at, so it was turned off", null),
            "calls_over_rate" => new(when, RoutineOutcome.DidNotRun, "a call was refused because more calls came in one hour than this server takes", null),
            "owner_not_admin" => new(when, RoutineOutcome.DidNotRun, "a call was refused because the person who made it is no longer an owner or admin of the space", null),
            _ => new(when, RoutineOutcome.DidNotRun, null, null),
        };
    }

    private static string[] DayNames(ImmutableSortedSet<DayOfWeek> days) =>
        [.. week.Where(days.Contains).Select(day => day.ToString())];

    private static string Past(int minute) => minute is 0 ? ", on the hour" : $", at {minute} past";

    private static bool Number(string text, int least, int most, out int value) =>
        int.TryParse(text, NumberStyles.None, CultureInfo.InvariantCulture, out value) && value >= least && value <= most;

    private static ImmutableSortedSet<DayOfWeek>? ReadDays(string text)
    {
        var days = ImmutableSortedSet.CreateBuilder<DayOfWeek>();
        foreach (var part in text.Split(','))
        {
            // Cron counts Sunday as 0 and also as 7.
            if (!Number(part, 0, 7, out var day))
            {
                return null;
            }

            days.Add((DayOfWeek)(day % 7));
        }

        return days.ToImmutable();
    }

    #endregion
}
