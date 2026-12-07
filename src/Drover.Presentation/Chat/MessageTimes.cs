namespace Drover.Ui.Chat;

public enum MessageTimeFormat
{
    TwelveHour,
    TwentyFourHour,
    Relative,
}

/// <summary>The compact and exact forms of a message's timestamp.</summary>
public static class MessageTimes
{
    #region Public Methods

    public static string Label(DateTimeOffset at, DateTimeOffset now, TimeZoneInfo zone,
        MessageTimeFormat format = MessageTimeFormat.TwelveHour)
    {
        var local = TimeZoneInfo.ConvertTime(at, zone);
        var today = TimeZoneInfo.ConvertTime(now, zone).Date;
        var days = (today - local.Date).Days;
        var elapsed = now - at;
        if (format is MessageTimeFormat.Relative && elapsed.TotalDays < 1)
        {
            return elapsed.TotalMinutes < 1 ? "just now"
                : elapsed.TotalHours < 1 ? $"{(int)elapsed.TotalMinutes}m ago"
                : $"{(int)elapsed.TotalHours}h ago";
        }

        if (days <= 0)
        {
            return local.ToString(ClockPattern(format), CultureInfo.InvariantCulture);
        }

        var months = (today.Year - local.Year) * 12 + today.Month - local.Month;
        if (local.Date.AddMonths(months) > today)
        {
            months--;
        }

        var age = months switch
        {
            >= 12 => Words.Count(months / 12, "year"),
            >= 1 => Words.Count(months, "month"),
            _ => Words.Count(days, "day"),
        };
        return $"{age} ago";
    }

    public static string Full(DateTimeOffset at, TimeZoneInfo zone,
        MessageTimeFormat format = MessageTimeFormat.TwelveHour)
    {
        var local = TimeZoneInfo.ConvertTime(at, zone);
        var culture = CultureInfo.CurrentCulture;
        return $"{local.ToString("D", culture)} {local.ToString(ClockPattern(format, seconds: true),
            CultureInfo.InvariantCulture)} (UTC{local.ToString("zzz", culture)})";
    }

    #endregion

    #region Private Methods

    private static string ClockPattern(MessageTimeFormat format, bool seconds = false) =>
        (format is MessageTimeFormat.TwentyFourHour, seconds) switch
        {
            (true, true) => "HH:mm:ss",
            (true, false) => "HH:mm",
            (false, true) => "h:mm:ss tt",
            _ => "h:mm tt",
        };

    #endregion
}
