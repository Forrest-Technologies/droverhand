namespace Drover.Companion.Phone;

/// <summary>
/// The arithmetic between a window on the display and the picture a bot is sent of it: how large the picture is,
/// where a point in it lies on the display, and whether another window is over that point now.
/// </summary>
public static class PhonePicture
{
    #region Constants

    public const string CoveredSentence = "Something else is over that point now. Look at the window again.";

    public const string GoneSentence = "That window is no longer on the screen. List the windows again.";

    #endregion

    #region Public Methods

    /// <summary>Keep every occluding window when an app appears before the window list catches up.</summary>
    public static void IncludeActive<T, TId>(List<T> windows, T active, Func<T, TId> id)
    {
        var activeId = id(active);

        if (!windows.Any(window => EqualityComparer<TId>.Default.Equals(id(window), activeId)))
        {
            windows.Insert(0, active);
        }
    }

    /// <summary>
    /// The size of the picture of an area: the area's own shape, its longest side at most
    /// <see cref="ConnectorLimits.MaxPictureSide"/>, never made larger than it is.
    /// </summary>
    public static ScreenSize Scaled(int width, int height) => Scaled(width, height, ConnectorLimits.MaxPictureSide);

    /// <summary>
    /// The size of the picture of an area: the area's own shape, its longest side at most <paramref name="side"/>,
    /// which is held to <see cref="ConnectorLimits.MaxPictureSide"/>, never made larger than it is.
    /// </summary>
    public static ScreenSize Scaled(int width, int height, int side)
    {
        if (width < 1 || height < 1)
        {
            return new ScreenSize(0, 0);
        }

        var most = Math.Clamp(side, 1, ConnectorLimits.MaxPictureSide);
        var longest = Math.Max(width, height);

        if (longest <= most)
        {
            return new ScreenSize(width, height);
        }

        return new ScreenSize(
            Math.Max(1, (int)((long)width * most / longest)),
            Math.Max(1, (int)((long)height * most / longest)));
    }

    /// <summary>
    /// Where a point of a window's last picture lies on the display: the middle of the area that pixel pictures.
    /// Null when the point is outside the picture.
    /// </summary>
    public static (int X, int Y)? OnDisplay(PhoneBounds window, ScreenSize picture, int x, int y)
    {
        if (window.IsEmpty || picture.Width < 1 || picture.Height < 1 || x < 0 || y < 0 || x >= picture.Width || y >= picture.Height)
        {
            return null;
        }

        return (
            window.Left + (int)(((2L * x) + 1) * window.Width / (2L * picture.Width)),
            window.Top + (int)(((2L * y) + 1) * window.Height / (2L * picture.Height)));
    }

    /// <summary>
    /// Where a point of the display lies in the picture of <paramref name="window"/>: the pixel that pictures it. Null
    /// when the point is outside the window. The other way from <see cref="OnDisplay"/>, so a point a tree gives a bot
    /// lands back where it was read.
    /// </summary>
    public static (int X, int Y)? InPicture(PhoneBounds window, ScreenSize picture, int x, int y)
    {
        if (window.IsEmpty || picture.Width < 1 || picture.Height < 1 || !window.Contains(x, y))
        {
            return null;
        }

        return (
            (int)Math.Min(picture.Width - 1, (long)(x - window.Left) * picture.Width / window.Width),
            (int)Math.Min(picture.Height - 1, (long)(y - window.Top) * picture.Height / window.Height));
    }

    /// <summary>
    /// Why a touch at a point of the display would not land in <paramref name="target"/>, or null when it would: the
    /// window is gone, the point is outside it, or a window above it is over the point. Read from the windows on the
    /// screen now, so the keyboard, a notification that dropped in, or a system question is never touched through the
    /// app beneath it.
    /// </summary>
    public static string? NotTheWindows(IReadOnlyList<PhoneWindowBox> windows, string target, int x, int y)
    {
        if (windows.FirstOrDefault(window => string.Equals(window.Id, target, StringComparison.Ordinal)) is not { } aimed)
        {
            return GoneSentence;
        }

        return !aimed.Bounds.Contains(x, y) || windows.Any(window => window.Layer > aimed.Layer && window.Bounds.Contains(x, y))
            ? CoveredSentence
            : null;
    }

    #endregion
}


/// <summary>Where one window is on the display, and how far up the stack: a higher layer is drawn over a lower one.</summary>
public sealed record PhoneWindowBox(string Id, PhoneBounds Bounds, int Layer);
