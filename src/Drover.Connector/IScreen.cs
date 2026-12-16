namespace Drover.Connector;

/// <summary>
/// The screen of the computer the connector runs on, as the desktop app supplies it. <see cref="ScreenJobs"/> checks
/// every job before it calls any member, so an implementation is handed only a window it listed whose app the person
/// allowed, a point inside the last picture it returned of that window, key names from the fixed list and text within
/// the limit, none of them refused by <see cref="ScreenLimits"/>. It holds the
/// platform, picture and driver code; this library holds none.
/// </summary>
public interface IScreen
{
    /// <summary>What a screen with no clipboard says.</summary>
    const string NoClipboardSentence = "This computer's screen has no clipboard a bot may use.";

    const string NoTouchSentence = "This computer's screen takes no touches. Use a click, a key or a scroll.";

    /// <summary>The primary display in pixels.</summary>
    Task<ScreenSize> Size(CancellationToken cancellationToken);

    /// <summary>True while the computer is locked, when nothing may run.</summary>
    Task<bool> Locked(CancellationToken cancellationToken);

    /// <summary>
    /// The open apps' windows, each with an id that stays the window's until it closes and with what the system calls
    /// its app. A window whose app the system does not name is refused by <see cref="ScreenJobs"/>.
    /// </summary>
    Task<IReadOnlyList<ScreenWindow>> Windows(CancellationToken cancellationToken);

    /// <summary>The id of the window that has focus, or null for none or one not listed. Never what the person types.</summary>
    Task<string?> Focused(CancellationToken cancellationToken);

    /// <summary>
    /// A picture of one window with its accessibility tree as text, or of the whole primary display with no tree when
    /// <paramref name="window"/> is null. The picture is a PNG whose longest side is at most
    /// <see cref="ConnectorLimits.MaxPictureSide"/> pixels.
    /// </summary>
    Task<ScreenCapture> Capture(string? window, CancellationToken cancellationToken);

    /// <summary>
    /// As <see cref="Capture(string?, CancellationToken)"/>, with the picture's longest side at most
    /// <see cref="ScreenPictureAsk.Side"/> and, where <see cref="ScreenPictureAsk.Quality"/> is given, a JPEG at that
    /// quality (<see cref="ScreenCapture.MediaType"/> says which came). A screen that cannot make one sends its usual
    /// PNG, which is what an implementation that does not override this does. A tree that gives points gives them in
    /// the pixels of the picture this returns.
    /// </summary>
    Task<ScreenCapture> Capture(string? window, ScreenPictureAsk ask, CancellationToken cancellationToken) =>
        Capture(window, cancellationToken);

    /// <summary>Refreshes the window's element ids without capturing or sending pixels.</summary>
    Task<string?> ReadTree(string window, CancellationToken cancellationToken) =>
        throw new ConnectorRefusedException("This screen needs a picture. Use local_look without treeOnly.");

    /// <summary>
    /// What kind of field typing would land in, read from the system now and not from an earlier tree: the element
    /// named, or with none the element of the window that has the keyboard. Asked before each piece of text and before
    /// a key that types. <see cref="ScreenField.Unknown"/> when it cannot be told, and nothing is typed then.
    /// </summary>
    Task<ScreenField> Field(string window, string? element, CancellationToken cancellationToken);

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
    Task<ScreenAct> Scroll(string window, ScreenTarget target, ScreenDirection direction, int clicks, bool foreground, CancellationToken cancellationToken);

    /// <summary>
    /// Sends one touch: every finger of <paramref name="strokes"/> down together, each along its own places. A
    /// computer without a touch screen a bot may use refuses in a sentence, which is what an implementation that does
    /// not override it does. <see cref="ScreenJobs"/> has checked the counts, the times and each point given in a
    /// picture's pixels.
    /// </summary>
    Task<ScreenAct> Touch(string window, IReadOnlyList<ScreenStroke> strokes, bool foreground, CancellationToken cancellationToken) =>
        throw new ConnectorRefusedException(NoTouchSentence);

    /// <summary>
    /// The app that opening would show, read from the system and before anything opens: the app whose name the
    /// computer shows as <paramref name="app"/>, or the one that opens <paramref name="link"/>, an absolute web link.
    /// Its <see cref="ScreenWindow.Id"/> means nothing. Throws <see cref="ConnectorRefusedException"/> with a sentence
    /// when none would, or when this computer cannot open apps for a bot.
    /// </summary>
    Task<ScreenWindow> Opener(string? app, Uri? link, CancellationToken cancellationToken);

    /// <summary>
    /// Opens the app <see cref="Opener"/> found, and in it the link when there is one. <see cref="ScreenJobs"/> has
    /// checked that app first.
    /// </summary>
    Task<ScreenAct> Open(ScreenWindow app, Uri? link, CancellationToken cancellationToken);

    /// <summary>
    /// The text on the computer's clipboard, or null or empty when it holds none. <see cref="ScreenJobs"/> never calls
    /// it for a phone, whose system lets only the app in front read the clipboard, and drops what it returns when it
    /// looks like a secret. Throws <see cref="ConnectorRefusedException"/> with a sentence when this screen has no
    /// clipboard a bot may read, which is what an implementation that does not override it does.
    /// </summary>
    Task<string?> ReadClipboard(CancellationToken cancellationToken) =>
        throw new ConnectorRefusedException(NoClipboardSentence);

    /// <summary>
    /// Replaces the clipboard's text with <paramref name="text"/>, which <see cref="ScreenJobs"/> has checked: within
    /// the limit and not a secret. Throws <see cref="ConnectorRefusedException"/> with a sentence when this screen has
    /// no clipboard a bot may write, which is what an implementation that does not override it does.
    /// </summary>
    Task WriteClipboard(string text, CancellationToken cancellationToken) =>
        throw new ConnectorRefusedException(NoClipboardSentence);

    /// <summary>
    /// The notifications showing now, as the system lists them, for every app including those no bot is let into:
    /// <see cref="ScreenJobs"/> keeps those out of what it sends. Throws <see cref="ConnectorRefusedException"/> with
    /// a sentence when this computer cannot list them, or its person has not allowed it to. Only an Android phone or
    /// tablet can; every other computer says so in words.
    /// </summary>
    Task<IReadOnlyList<ScreenNotification>> Notifications(CancellationToken cancellationToken) =>
        throw new ConnectorRefusedException(ScreenNotifications.NotOnThisComputerSentence);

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


/// <summary>
/// Whether a field may be typed into. Only <see cref="Open"/> is typed into: a field the tree marks as secure (a
/// password field) never is, and neither is one the system cannot describe.
/// </summary>
public enum ScreenField
{
    Unknown,
    Open,
    Secure,
}


/// <summary>Which way a scroll moves what the window shows: down shows what is below, as a wheel turned toward the person.</summary>
public enum ScreenDirection
{
    Up,
    Down,
    Left,
    Right,
}


public enum ScreenButton
{
    Left,
    Right,
    Middle,
}


/// <summary>
/// One open window. <see cref="AppId"/> is what the system calls the window's app and the app cannot change while it
/// runs: its bundle identifier on macOS, the name of its program file on Windows, its desktop entry or program name on
/// Linux. <see cref="ScreenLimits"/> and the person's yes go by it, never by <see cref="Title"/>, which the app writes.
/// </summary>
public sealed record ScreenWindow(string Id, string App, string? Title, string? AppId)
{
    public bool IsHome { get; init; }
}


/// <summary>
/// One notification showing: the app that posted it as the system names it, what the system calls that app
/// (<see cref="ScreenWindow.AppId"/>, which <see cref="ScreenLimits"/> goes by), its title and its text as the app
/// wrote them, and when it was posted. Prints nothing of what it says, so no notification reaches a log.
/// </summary>
public sealed record ScreenNotification(string App, string? AppId, string? Title, string? Text, DateTimeOffset Time)
{
    public override string ToString() => nameof(ScreenNotification);
}


/// <summary>A size in pixels.</summary>
public readonly record struct ScreenSize(int Width, int Height);


/// <summary>Where an action lands: an element of the window's tree, a point in its last picture, or neither.</summary>
public readonly record struct ScreenTarget(string? Element, int? X, int? Y);


/// <summary>
/// A place a finger passes: the target, or with none the middle of the window, moved by <see cref="Dx"/> and
/// <see cref="Dy"/>, each a share of the window's shorter side from -1 to 1.
/// </summary>
public readonly record struct ScreenTouchPoint(ScreenTarget Target, double Dx, double Dy);


/// <summary>
/// One finger of a touch: down at the first point <see cref="StartMs"/> after the touch begins, still for
/// <see cref="HoldMs"/>, through the other points over <see cref="Ms"/>, then up.
/// </summary>
public sealed record ScreenStroke(IReadOnlyList<ScreenTouchPoint> Points, int Ms, int StartMs, int HoldMs);


/// <summary>
/// A picture of a window or of the display, its size in pixels, and the window's tree as text. The bytes are a PNG
/// unless <see cref="MediaType"/> says <c>image/jpeg</c>. Prints only its size, so the picture and what the screen
/// showed never reach a log.
/// </summary>
public sealed record ScreenCapture(byte[] Picture, int Width, int Height, string? Tree)
{
    public string MediaType { get; init; } = PictureFormat.Png;

    public override string ToString() => $"{nameof(ScreenCapture)} {{ {Width} by {Height} }}";
}


/// <summary>
/// How a look wants its picture: its longest side in pixels, within <see cref="ConnectorLimits.MinPictureSide"/> and
/// <see cref="ConnectorLimits.MaxPictureSide"/>, and a JPEG at <see cref="Quality"/> from 1 to 100, or a PNG when
/// null. <see cref="ScreenJobs"/> has bounded both before a screen is handed them.
/// </summary>
public readonly record struct ScreenPictureAsk(int Side, int? Quality);


/// <summary>
/// Whose job it is: the connector that claimed it, and the names its sentences use, as the server gave them at
/// pairing.
/// </summary>
public sealed record ScreenCaller(Guid Connector, string Computer, string Person);
