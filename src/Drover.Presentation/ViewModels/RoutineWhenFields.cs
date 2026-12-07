namespace Drover.Presentation.ViewModels;

/// <summary>
/// The "When" part of writing a routine: one choice of rhythm, then only that rhythm's fields, and under them the
/// sentence the routine will be listed as. Nobody has to know cron to use it. Each change hands back a new value.
/// </summary>
public static class RoutineWhenFields
{
    #region Private Fields

    private static readonly ChoiceOption[] rhythms =
    [
        new(nameof(RoutineRhythm.EveryDay), "Every day"),
        new(nameof(RoutineRhythm.Weekdays), "Every weekday"),
        new(nameof(RoutineRhythm.ChosenDays), "On days I choose"),
        new(nameof(RoutineRhythm.DayOfMonth), "Once a month"),
        new(nameof(RoutineRhythm.EveryHours), "Every few hours"),
        new(nameof(RoutineRhythm.Custom), "Custom"),
    ];

    #endregion

    #region Properties

    public static string WhenLabel => "When";

    public static IReadOnlyList<ChoiceOption> Rhythms => rhythms;

    public static string DaysLegend => "Days";

    public static string DayOfMonthLabel => "Day of the month";

    public static IReadOnlyList<ChoiceOption> DayOfMonthOptions =>
        [.. Enumerable.Range(1, RoutineWords.LastDayEveryMonthHas).Select(day => new ChoiceOption(Number(day), Number(day)))];

    public static string DayOfMonthHint => $"1 to {RoutineWords.LastDayEveryMonthHas}, so it runs every month. For the end of the month, use Custom.";

    public static string HoursLabel => "Every how many hours";

    public static IReadOnlyList<ChoiceOption> HoursOptions =>
        [.. RoutineWords.EvenHours.Select(hours => new ChoiceOption(Number(hours), Words.Count(hours, "hour")))];

    public static string MinuteLabel => "Minutes past the hour";

    public static string CronLabel => "Cron expression";

    public static string CronHint => "Five fields: minute, hour, day of month, month, day of week.";

    public static string AtLabel => "At";

    public static string HourLabel => "Hour";

    public static string MinuteOfHourLabel => "Minute";

    public static IReadOnlyList<ChoiceOption> HourOptions => [.. Enumerable.Range(0, 24).Select(hour => new ChoiceOption(Number(hour), Two(hour)))];

    public static IReadOnlyList<ChoiceOption> MinuteOptions => [.. Enumerable.Range(0, 60).Select(minute => new ChoiceOption(Number(minute), Two(minute)))];

    public static string TimeZoneLabel => "Time zone";

    public static string TimeZoneHint => "A zone name, such as Europe/Berlin.";

    public static string TimeZonesFailed => "DroverHand could not load the list of time zones. Type a zone name.";

    public static string TimeZonesLoading => "Loading the time zones.";

    public static string ZoneSearchLabel => "Search time zones";

    public static string ThisDevice => "This device";

    public static string AllTimeZones => "All time zones";

    public static string NoTimeZone => "No time zone matches.";

    public static string MoreTimeZones => "More time zones";

    public static string EarlierTimeZones => "Earlier time zones";

    public static string ChooseZoneTitle => "Choose a time zone";

    public static string CloseZones => "Close";

    public static string LocalTimeZone => IanaId(TimeZoneInfo.Local) ?? "UTC";

    #endregion

    #region Public Methods

    /// <summary>The time of day is asked for every rhythm but every few hours and a custom expression.</summary>
    public static bool AtShown(RoutineWhen when) => when.Rhythm is not (RoutineRhythm.EveryHours or RoutineRhythm.Custom);

    public static string Hour(RoutineWhen when) => Number(when.Time.Hour);

    public static string MinuteOfHour(RoutineWhen when) => Number(when.Time.Minute);

    public static string Number(int value) => value.ToString(CultureInfo.InvariantCulture);

    /// <summary>What the fields come to, in words, always shown so a change to it is announced.</summary>
    public static string Reads(RoutineWhen when, string timeZone, string? serverProblem, IReadOnlyList<DateTimeOffset>? next, string? checkFailure = null) =>
        (RoutineWords.Cron(when), serverProblem) switch
        {
            (null, _) when when.Rhythm is RoutineRhythm.ChosenDays => "Choose at least one day.",
            (null, _) when when.Rhythm is RoutineRhythm.Custom => "Write the expression. DroverHand checks it as you type.",
            (null, _) => "That number is out of range.",
            ({ } cron, { Length: > 0 }) when RoutineWords.Describe(cron) is null => $"The expression {cron} cannot be saved as it is.",
            ({ } cron, _) when RoutineWords.Describe(cron) is null && next is { Count: > 0 } times =>
                $"Runs on the expression {cron}, {RoutineWords.Zone(timeZone)}. Next: {string.Join("; ", times.Select(time => RoutineWords.Moment(time, timeZone)))}.",
            ({ } cron, _) when RoutineWords.Describe(cron) is null && checkFailure is null =>
                $"Runs on the expression {cron}, {RoutineWords.Zone(timeZone)}. Checking it.",
            ({ } cron, _) when RoutineWords.Describe(cron) is null =>
                $"Runs on the expression {cron}, {RoutineWords.Zone(timeZone)}.",
            ({ } cron, _) => $"Reads as: {RoutineWords.Sentence(cron, timeZone)}.",
        };

    public static RoutineWhen ChooseRhythm(RoutineWhen when, string value) => when with { Rhythm = Enum.Parse<RoutineRhythm>(value) };

    public static RoutineWhen ToggleDay(RoutineWhen when, DayOfWeek day, bool chosen) =>
        when with { Days = chosen ? when.Days.Add(day) : when.Days.Remove(day) };

    /// <summary>A choice that is not a day every month has changes nothing.</summary>
    public static RoutineWhen SetDayOfMonth(RoutineWhen when, string text) =>
        Chosen(text, 1, RoutineWords.LastDayEveryMonthHas) is { } day ? when with { DayOfMonth = day } : when;

    /// <summary>A choice that is not one of the steps offered changes nothing.</summary>
    public static RoutineWhen SetHours(RoutineWhen when, string text) =>
        Chosen(text, 1, 23) is { } hours && RoutineWords.EvenHours.Contains(hours) ? when with { Hours = hours } : when;

    /// <summary>The hour of the time of day, 0 to 23. The minute stays as it was.</summary>
    public static RoutineWhen SetHour(RoutineWhen when, string text) =>
        Chosen(text, 0, 23) is { } hour ? when with { Time = new TimeOnly(hour, when.Time.Minute) } : when;

    /// <summary>The minute of the time of day, or past the hour, 0 to 59. The hour stays as it was.</summary>
    public static RoutineWhen SetMinuteOfHour(RoutineWhen when, string text) =>
        Chosen(text, 0, 59) is { } minute ? when with { Time = new TimeOnly(when.Time.Hour, minute) } : when;

    public static RoutineWhen SetCron(RoutineWhen when, string text) => when with { Cron = text };

    #endregion

    #region Private Methods

    private static string? IanaId(TimeZoneInfo zone) =>
        zone.HasIanaId ? zone.Id : TimeZoneInfo.TryConvertWindowsIdToIanaId(zone.Id, out var id) ? id : null;

    private static string Two(int value) => value.ToString("00", CultureInfo.InvariantCulture);

    private static int? Chosen(string text, int least, int most) =>
        int.TryParse(text, NumberStyles.None, CultureInfo.InvariantCulture, out var value) && value >= least && value <= most ? value : null;

    #endregion
}
