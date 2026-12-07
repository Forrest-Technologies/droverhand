namespace Drover.Engine.Initiative;

/// <summary>The moments of a person's initiative that depend on their own clock: their brief time and their day.</summary>
public static class InitiativeSchedule
{
    #region Public Methods

    /// <summary>
    /// The next brief time after <paramref name="after"/>: <paramref name="briefTime"/> on the person's next weekday, in
    /// their time zone. A time the clock skips when it changes (a spring-forward gap) is taken an hour later.
    /// </summary>
    public static DateTimeOffset NextBrief(TimeOnly briefTime, TimeZoneInfo zone, DateTimeOffset after)
    {
        var localNow = TimeZoneInfo.ConvertTime(after, zone);

        for (var day = 0; day <= 7; day++)
        {
            var date = DateOnly.FromDateTime(localNow.Date.AddDays(day));

            if (date.DayOfWeek is DayOfWeek.Saturday or DayOfWeek.Sunday)
            {
                continue;
            }

            var candidate = ToUtc(date.ToDateTime(briefTime), zone);

            if (candidate > after)
            {
                return candidate;
            }
        }

        throw new InvalidOperationException("A week always holds a weekday after now.");
    }

    /// <summary>
    /// When quiet hours end, if <paramref name="moment"/> falls inside them, and null when it does not. Quiet hours may
    /// run across midnight (21:00 to 07:00), and are the person's own, in their time zone.
    /// </summary>
    public static DateTimeOffset? QuietEnd(InitiativeQuietHours quiet, TimeZoneInfo zone, DateTimeOffset moment)
    {
        if (quiet.Start == quiet.End)
        {
            return null;
        }

        var local = TimeZoneInfo.ConvertTime(moment, zone);
        var time = TimeOnly.FromTimeSpan(local.TimeOfDay);
        var wraps = quiet.Start > quiet.End;
        var inside = wraps ? time >= quiet.Start || time < quiet.End : time >= quiet.Start && time < quiet.End;

        if (!inside)
        {
            return null;
        }

        var endsTomorrow = wraps && time >= quiet.Start;
        var date = DateOnly.FromDateTime(local.Date.AddDays(endsTomorrow ? 1 : 0));
        return ToUtc(date.ToDateTime(quiet.End), zone);
    }

    /// <summary>The start of the person's next day, in their time zone: when "pause for today" ends.</summary>
    public static DateTimeOffset NextMidnight(TimeZoneInfo zone, DateTimeOffset after)
    {
        var localNow = TimeZoneInfo.ConvertTime(after, zone);
        return ToUtc(localNow.Date.AddDays(1), zone);
    }

    #endregion

    #region Private Methods

    private static DateTimeOffset ToUtc(DateTime local, TimeZoneInfo zone)
    {
        var unspecified = DateTime.SpecifyKind(local, DateTimeKind.Unspecified);

        if (zone.IsInvalidTime(unspecified))
        {
            unspecified = unspecified.AddHours(1);
        }

        var offset = zone.IsAmbiguousTime(unspecified)
            ? zone.GetAmbiguousTimeOffsets(unspecified).Max()
            : zone.GetUtcOffset(unspecified);
        return new DateTimeOffset(unspecified, offset).ToUniversalTime();
    }

    #endregion
}
