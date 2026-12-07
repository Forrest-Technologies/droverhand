namespace Drover.Engine.Bots;

/// <summary>
/// The time zones a routine can be set to: the server's own, kept to the names the schedule check accepts. The server
/// is the source because a device may know its zones by other names, and the server is what resolves the name when
/// the routine is due.
/// </summary>
public static class ScheduleTimeZones
{
    #region Private Fields

    private static readonly Lazy<IReadOnlyList<TimeZoneInfo>> zones = new(() =>
    [
        .. TimeZoneInfo.GetSystemTimeZones()
            .Append(TimeZoneInfo.Utc)
            .Where(zone => TimeZoneInfo.TryFindSystemTimeZoneById(zone.Id, out _))
            .DistinctBy(zone => zone.Id, StringComparer.Ordinal)
            .OrderBy(zone => zone.Id, StringComparer.Ordinal),
    ]);

    #endregion

    #region Public Methods

    /// <summary>Every zone by name, with its offset from UTC at <paramref name="now"/>, in minutes, ordered by name.</summary>
    public static List<(string Id, int OffsetMinutes)> List(DateTimeOffset now) =>
        [.. zones.Value.Select(zone => (zone.Id, (int)zone.GetUtcOffset(now).TotalMinutes))];

    #endregion
}
