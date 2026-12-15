namespace Drover.Connector.Tests;

/// <summary>
/// A screen with two sample windows that does nothing and remembers every call. A test sets what has focus, which
/// windows cannot be used in the background, which fields are secure, and what happens when an action arrives.
/// </summary>
public sealed class FakeScreen : IScreen
{
    #region Constants

    public const string Mail = "w-mail";

    public const string Notes = "w-notes";

    public const string Tree = "window \"Inbox (sample)\"\n  button \"Reply\" [e12]\n  text field \"Search\" [e13]";

    /// <summary>The start of a PNG and some bytes after it: enough for a library that holds no image code.</summary>
    public static readonly byte[] Png = [0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A, 1, 2, 3, 4, 5, 6, 7, 8];

    /// <summary>The start of a JPEG and some bytes after it, as <see cref="Png"/> is of a PNG.</summary>
    public static readonly byte[] Jpeg = [0xFF, 0xD8, 0xFF, 0xE0, 0, 16, 1, 2, 3, 4, 5, 6, 7, 8];

    public const string MailApp = "com.sample.mail";

    public const string NotesApp = "com.sample.notes";

    #endregion

    #region Properties

    public List<ScreenWindow> OnScreen { get; } =
    [
        new(Mail, "Mail", "Inbox (sample)", MailApp),
        new(Notes, "Notes", "Shopping (sample)", NotesApp),
    ];

    /// <summary>The apps that can be opened by name or that open links, by name; a link opens the first.</summary>
    public List<ScreenWindow> Installed { get; } =
    [
        new("app-browser", "Browser (sample)", null, "com.sample.browser"),
        new("app-maps", "Maps (sample)", null, "com.sample.maps"),
    ];

    /// <summary>The notifications showing, in no order, for a phone's screen.</summary>
    public List<ScreenNotification> Posted { get; } = [];

    /// <summary>True when its person has not allowed the screen to read notifications.</summary>
    public bool NotificationAccessOff { get; set; }

    /// <summary>The elements the tree marks as secure.</summary>
    public HashSet<string> SecureElements { get; } = [];

    /// <summary>What kind of field has the keyboard, for typing that names no element.</summary>
    public ScreenField HasKeyboard { get; set; } = ScreenField.Open;

    public ScreenCapture Picture { get; set; } = new(Png, 800, 600, Tree);

    /// <summary>What each look asked its picture to be, in order.</summary>
    public List<ScreenPictureAsk> Asks { get; } = [];

    /// <summary>The picture a look gets for what it asked. With none, every look gets <see cref="Picture"/>.</summary>
    public Func<ScreenPictureAsk, ScreenCapture>? Sized { get; set; }

    /// <summary>The tree each read of it gets, by how many reads there have been. With none, every read gets the picture's.</summary>
    public Func<int, string?>? OnTree { get; set; }

    /// <summary>True for a screen that takes no touches, as a desktop is.</summary>
    public bool NoTouch { get; set; }

    public string? HasFocus { get; set; }

    public bool IsLocked { get; set; }

    /// <summary>The text on the clipboard, or null for none.</summary>
    public string? Clipboard { get; set; }

    public HashSet<string> NeedForeground { get; } = [];

    /// <summary>Runs as each action arrives, before it is remembered, with the calls so far.</summary>
    public Func<Touch, Task>? OnAction { get; set; }

    /// <summary>Every call of any member but <see cref="Size"/>, in order.</summary>
    public ConcurrentQueue<Touch> Calls { get; } = new();

    public IEnumerable<Touch> Actions => Calls.Where(call => call.Name is "click" or "type" or "key" or "scroll" or "open" or "touch");

    public int Releases => Calls.Count(call => call.Name == "release");

    #endregion

    #region Interface Implementations

    public Task<ScreenSize> Size(CancellationToken cancellationToken) => Task.FromResult(new ScreenSize(2560, 1440));

    public Task<bool> Locked(CancellationToken cancellationToken)
    {
        Calls.Enqueue(new Touch("locked"));
        return Task.FromResult(IsLocked);
    }

    public Task<IReadOnlyList<ScreenWindow>> Windows(CancellationToken cancellationToken)
    {
        Calls.Enqueue(new Touch("windows"));
        return Task.FromResult<IReadOnlyList<ScreenWindow>>([.. OnScreen]);
    }

    public Task<ScreenField> Field(string window, string? element, CancellationToken cancellationToken)
    {
        cancellationToken.ThrowIfCancellationRequested();
        Calls.Enqueue(new Touch("field", window, element));
        return Task.FromResult(element is null ? HasKeyboard : SecureElements.Contains(element) ? ScreenField.Secure : ScreenField.Open);
    }

    public Task<string?> Focused(CancellationToken cancellationToken)
    {
        cancellationToken.ThrowIfCancellationRequested();
        Calls.Enqueue(new Touch("focused"));
        return Task.FromResult(HasFocus);
    }

    public Task<string?> ReadTree(string window, CancellationToken cancellationToken)
    {
        Calls.Enqueue(new Touch("tree", window));
        return Task.FromResult(OnTree is null ? Picture.Tree : OnTree(Calls.Count(call => call.Name == "tree")));
    }

    Task<ScreenAct> IScreen.Touch(string window, IReadOnlyList<ScreenStroke> strokes, bool foreground, CancellationToken cancellationToken) =>
        NoTouch
            ? throw new ConnectorRefusedException(IScreen.NoTouchSentence)
            : Action(
                new Touch(
                    "touch",
                    window,
                    string.Join(
                        " | ",
                        strokes.Select(stroke =>
                            $"{string.Join(">", stroke.Points.Select(point => $"{point.Target.Element}{point.Target.X},{point.Target.Y}{(point.Dx == 0 && point.Dy == 0 ? string.Empty : FormattableString.Invariant($"+{point.Dx:0.##},{point.Dy:0.##}"))}"))} {stroke.StartMs}/{stroke.HoldMs}/{stroke.Ms}")),
                    foreground),
                cancellationToken);

    public Task<ScreenCapture> Capture(string? window, CancellationToken cancellationToken)
    {
        Calls.Enqueue(new Touch("capture", window));
        return Task.FromResult(Picture);
    }

    public Task<ScreenCapture> Capture(string? window, ScreenPictureAsk ask, CancellationToken cancellationToken)
    {
        Asks.Add(ask);
        var captured = Capture(window, cancellationToken);
        return Sized is null ? captured : Task.FromResult(Sized(ask) with { Tree = Picture.Tree });
    }

    public Task<ScreenAct> Click(string window, ScreenTarget target, ScreenButton button, bool twice, bool foreground, CancellationToken cancellationToken) =>
        Action(new Touch("click", window, $"{target.Element}{target.X},{target.Y} {button} {twice}", foreground), cancellationToken);

    public Task<ScreenAct> Type(string window, string? element, string text, bool foreground, CancellationToken cancellationToken) =>
        Action(new Touch("type", window, text, foreground), cancellationToken);

    public Task<ScreenAct> Key(string window, IReadOnlyList<string> keys, bool foreground, CancellationToken cancellationToken) =>
        Action(new Touch("key", window, string.Join('+', keys), foreground), cancellationToken);

    public Task<ScreenAct> Scroll(string window, ScreenTarget target, ScreenDirection direction, int clicks, bool foreground, CancellationToken cancellationToken) =>
        Action(new Touch("scroll", window, $"{direction.ToString().ToLowerInvariant()} {clicks}", foreground), cancellationToken);

    public Task<ScreenWindow> Opener(string? app, Uri? link, CancellationToken cancellationToken)
    {
        Calls.Enqueue(new Touch("opener", null, app ?? link?.AbsoluteUri));
        var found = link is not null
            ? Installed.FirstOrDefault()
            : Installed.FirstOrDefault(installed => string.Equals(installed.App, app, StringComparison.OrdinalIgnoreCase));
        return found is null ? throw new ConnectorRefusedException("No app on this sample screen is called that.") : Task.FromResult(found);
    }

    public Task<ScreenAct> Open(ScreenWindow app, Uri? link, CancellationToken cancellationToken) =>
        Action(new Touch("open", app.AppId, link?.AbsoluteUri ?? app.App), cancellationToken);

    public Task<string?> ReadClipboard(CancellationToken cancellationToken)
    {
        Calls.Enqueue(new Touch("clipboard_read"));
        return Task.FromResult(Clipboard);
    }

    public Task WriteClipboard(string text, CancellationToken cancellationToken)
    {
        Calls.Enqueue(new Touch("clipboard_write", null, text));
        Clipboard = text;
        return Task.CompletedTask;
    }

    public Task<IReadOnlyList<ScreenNotification>> Notifications(CancellationToken cancellationToken)
    {
        Calls.Enqueue(new Touch("notifications"));
        return NotificationAccessOff
            ? throw new ConnectorRefusedException(PhoneGuide.NotificationAccessSentence)
            : Task.FromResult<IReadOnlyList<ScreenNotification>>([.. Posted]);
    }

    public Task Release(CancellationToken cancellationToken)
    {
        Calls.Enqueue(new Touch("release"));
        return Task.CompletedTask;
    }

    #endregion

    #region Private Methods

    private async Task<ScreenAct> Action(Touch call, CancellationToken cancellationToken)
    {
        cancellationToken.ThrowIfCancellationRequested();

        if (OnAction is not null)
        {
            await OnAction(call);
        }

        Calls.Enqueue(call);

        if (!call.Foreground && NeedForeground.Contains(call.Window!))
        {
            return ScreenAct.NotInBackground;
        }

        if (call.Foreground)
        {
            HasFocus = call.Window;
        }

        return ScreenAct.Done;
    }

    #endregion

    #region Nested Types

    public sealed record Touch(string Name, string? Window = null, string? Detail = null, bool Foreground = false);

    #endregion
}
