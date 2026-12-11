namespace Drover.Companion.Phone;

/// <summary>
/// The swipe a scroll at a point is on a phone: the finger moves the other way from the direction, as a person's
/// does to see what is below or to the right, far enough to move a list or turn a home screen's page, and kept inside
/// the area it is given.
/// </summary>
public static class PhoneSwipe
{
    #region Public Methods

    /// <summary>
    /// Where the finger starts and ends for <paramref name="clicks"/> wheel clicks at a point. One click is three
    /// tenths of the area's side, each more a tenth, up to nine tenths. The swipe is centered on the point and moved
    /// whole to fit inside <paramref name="area"/>, so it keeps its length and its way.
    /// </summary>
    public static ((int X, int Y) From, (int X, int Y) To) For(PhoneBounds area, int x, int y, ScreenDirection direction, int clicks)
    {
        var across = direction is ScreenDirection.Left or ScreenDirection.Right;
        var (low, high, at) = across ? (area.Left, area.Right - 1, x) : (area.Top, area.Bottom - 1, y);
        var extent = Math.Max(0, high - low);
        var reach = extent * (2 + Math.Clamp(clicks, 1, 7)) / 10;

        // Down and right show what lies further on, which is the finger moving up or to the left.
        var sign = direction is ScreenDirection.Down or ScreenDirection.Right ? -1 : 1;
        var start = Math.Clamp(at - (sign * reach / 2), low, high);
        var end = start + (sign * reach);

        if (end < low)
        {
            start += low - end;
            end = low;
        }
        else if (end > high)
        {
            start -= end - high;
            end = high;
        }

        var other = across
            ? Math.Clamp(y, area.Top, Math.Max(area.Top, area.Bottom - 1))
            : Math.Clamp(x, area.Left, Math.Max(area.Left, area.Right - 1));

        return across ? ((start, other), (end, other)) : ((other, start), (other, end));
    }

    #endregion
}
