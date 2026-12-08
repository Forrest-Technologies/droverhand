namespace Drover.Engine.Runs;

/// <summary>
/// The waiting list's cursor. A call id is a hash, so the place is when the run began to wait and then the id.
/// Callers pass the text back as <c>after</c> and do not read it.
/// </summary>
public static class WaitingCursor
{
    #region Public Methods

    public static string Write(DateTimeOffset at, Guid id) =>
        $"{at.ToUniversalTime().Ticks.ToString(CultureInfo.InvariantCulture)}.{id:N}";

    public static bool TryRead(string text, out WaitingPlace place)
    {
        place = default;
        var parts = text.Split('.');

        if (parts.Length != 2
            || !long.TryParse(parts[0], NumberStyles.None, CultureInfo.InvariantCulture, out var ticks)
            || ticks < DateTimeOffset.MinValue.Ticks
            || ticks > DateTimeOffset.MaxValue.Ticks
            || !Guid.TryParseExact(parts[1], "N", out var id))
        {
            return false;
        }

        place = new WaitingPlace(new DateTimeOffset(ticks, TimeSpan.Zero), id);
        return true;
    }

    #endregion
}
