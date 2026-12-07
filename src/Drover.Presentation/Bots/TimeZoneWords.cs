namespace Drover.Ui.Bots;

/// <summary>
/// A time zone as the routine form says it and searches for it: "Europe/Berlin, UTC+1". The server gives the names and
/// how far each is from UTC now, so no device needs a time zone database of its own to read them.
/// </summary>
public static class TimeZoneWords
{
    #region Public Methods

    /// <summary>"UTC+1", "UTC+5:30", "UTC-8", or "UTC" for no difference.</summary>
    public static string Offset(int minutes)
    {
        if (minutes == 0)
        {
            return "UTC";
        }

        var size = Math.Abs(minutes);
        var time = size % 60 == 0
            ? (size / 60).ToString(CultureInfo.InvariantCulture)
            : string.Create(CultureInfo.InvariantCulture, $"{size / 60}:{size % 60:00}");
        return $"UTC{(minutes < 0 ? '-' : '+')}{time}";
    }

    /// <summary>"Europe/Berlin, UTC+1". A zone the server did not list, or a list not loaded, is its name alone.</summary>
    public static string Label(string zone, IReadOnlyList<TimeZoneChoice>? known) =>
        known?.FirstOrDefault(choice => choice.Id == zone) is { } found ? Label(found) : zone;

    public static string Label(TimeZoneChoice choice) => choice.Id == "UTC" ? "UTC" : $"{choice.Id}, {Offset(choice.OffsetMinutes)}";

    /// <summary>
    /// The zones whose name holds the words typed, in any case, a space standing for an underscore: "new york" finds
    /// America/New_York and "berl" finds Europe/Berlin. Nothing typed keeps them all.
    /// </summary>
    public static IReadOnlyList<TimeZoneChoice> Search(IReadOnlyList<TimeZoneChoice> zones, string query)
    {
        var wanted = query.Trim().Replace(' ', '_');
        return wanted.Length == 0 ? zones : [.. zones.Where(zone => zone.Id.Contains(wanted, StringComparison.OrdinalIgnoreCase))];
    }

    #endregion
}
