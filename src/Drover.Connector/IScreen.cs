namespace Drover.Connector;

/// <summary>
/// The screen of the computer the connector runs on, as the desktop app supplies it. <see cref="ScreenJobs"/> checks
/// every job before it calls any member, so an implementation is handed only a window it listed, a point inside the
/// last picture it returned of that window, key names from the fixed list and text within the limit. It holds the
/// platform, picture and driver code; this library holds none.
/// </summary>
public interface IScreen
{
    /// <summary>The primary display in pixels.</summary>
    Task<ScreenSize> Size(CancellationToken cancellationToken);

    /// <summary>True while the computer is locked, when nothing may run.</summary>
    Task<bool> Locked(CancellationToken cancellationToken);

    /// <summary>The open apps' windows, each with an id that stays the window's until it closes.</summary>
    Task<IReadOnlyList<LocalScreenWindow>> Windows(CancellationToken cancellationToken);

    /// <summary>The id of the window that has focus, or null for none or one not listed. Never what the person types.</summary>
    Task<string?> Focused(CancellationToken cancellationToken);

    /// <summary>
    /// A picture of one window with its accessibility tree as text, or of the whole primary display with no tree when
    /// <paramref name="window"/> is null. The picture is a PNG whose longest side is at most
    /// <see cref="ConnectorLimits.MaxPictureSide"/> pixels.
    /// </summary>
    Task<ScreenCapture> Capture(string? window, CancellationToken cancellationToken);

    /// <summary>Clicks an element of the window's tree, or a point in the pixels of the last picture of that window.</summary>
    Task<ScreenAct> Click(string window, ScreenTarget target, ScreenButton button, bool twice, bool foreground, CancellationToken cancellationToken);

    /// <summary>
    /// Types one piece of a text into the window, or into one element of it. A longer text arrives as several calls,
    /// in order, each adding to the one before.
    /// </summary>
    Task<ScreenAct> Type(string window, string? element, string text, bool foreground, CancellationToken cancellationToken);

    /// <summary>Presses the keys together in the window and lets them go.</summary>
    Task<ScreenAct> Key(string window, IReadOnlyList<string> keys, bool foreground, CancellationToken cancellationToken);

    /// <summary>Scrolls by wheel clicks at the target, or where the window last scrolled when it has none.</summary>
    Task<ScreenAct> Scroll(string window, ScreenTarget target, bool up, int clicks, bool foreground, CancellationToken cancellationToken);

    /// <summary>Lets go of every modifier key and mouse button an action may still hold.</summary>
    Task Release(CancellationToken cancellationToken);
}


/// <summary>
/// What an action on the screen came to. <see cref="NotInBackground"/> is the answer to an action asked for in the
/// background that the system cannot do without bringing the window forward and moving the person's pointer.
/// </summary>
public enum ScreenAct
{
    Done,
    NotInBackground,
}


public enum ScreenButton
{
    Left,
    Right,
    Middle,
}


/// <summary>A size in pixels.</summary>
public readonly record struct ScreenSize(int Width, int Height);


/// <summary>Where an action lands: an element of the window's tree, a point in its last picture, or neither.</summary>
public readonly record struct ScreenTarget(string? Element, int? X, int? Y);


/// <summary>
/// A picture of a window or of the display as PNG bytes, its size in pixels, and the window's tree as text. Prints
/// only its size, so the picture and what the screen showed never reach a log.
/// </summary>
public sealed record ScreenCapture(byte[] Picture, int Width, int Height, string? Tree)
{
    public override string ToString() => $"{nameof(ScreenCapture)} {{ {Width} by {Height} }}";
}


/// <summary>
/// Whose job it is: the connector that claimed it, and the names its sentences use, as the server gave them at
/// pairing.
/// </summary>
public sealed record ScreenCaller(Guid Connector, string Computer, string Person);
