namespace Drover.Presentation.ViewModels.Bots;

/// <summary>
/// A bot's sandbox screen, live, wherever a person looks at it: on the sandbox screen and beside the conversation.
/// Its job: let a person watch what the bot does on its screen and take over the mouse and keyboard when they choose.
/// The picture refreshes on its own every two seconds while it is shown, the sandbox runs, and the app is visible,
/// waits longer after each failure, and is fetched again soon after anything a person sends. It can be enlarged and
/// moved (<see cref="ScreenZoom"/>); a tap still lands on the sandbox pixel under it. A sandbox that is not made yet
/// or is paused is never started by looking: the person starts or resumes it here with one button, and a failure says
/// why in the server's words. The sandbox's state comes from whatever shows the screen, which reads it; this model
/// only reads the picture. The server does everything.
/// </summary>
public sealed partial class SandboxScreenViewModel(
    DroverApi api,
    SessionState session,
    TimeProvider time,
    ILogger<SandboxScreenViewModel> logger) : ObservableObject, IAsyncDisposable
{
    #region Private Fields

    private CancellationTokenSource? stopping;

    private Guid botId;

    private string botName = string.Empty;

    private BotSandboxStatus? status;

    private bool held;

    private bool heldSeen;

    private bool visible = true;

    /// <summary>The person asked for the sandbox to be started or resumed here, and its state does not say running yet.</summary>
    private bool waking;

    /// <summary>The person's last start here failed, so a sandbox left starting can be tried again.</summary>
    private bool wakeFailed;

    private bool enterAfter;

    private string typed = string.Empty;

    private int failures;

    private Task? watching;

    /// <summary>Set when a person sent something, so the next picture comes soon. Set twice, it is still one picture.</summary>
    private TaskCompletionSource soon = NewSoon();

    // Touches go to the sandbox one after another, in the order the fingers made them.
    private Task touches = Task.CompletedTask;

    private int touchesWaiting;

    // Each control session, and each bot, is its own session of touches: a touch queued in one is never sent in
    // another, and a wheel count belongs to the session that made it.
    private int touchSession;

    // Wheel steps not sent yet: below zero turns down, above zero up. They go together in one scroll.
    private int wheel;

    // True while a scroll is queued or on its way for this session, which takes the steps that arrive meanwhile.
    private bool wheelQueued;

    private (int X, int Y) wheelAt;

    private (int X, int Y)? dragFrom;

    // What the keyboard sent that has not gone yet, in order. Characters typed one after another go as one text.
    private readonly List<SandboxInputRequest> keyboard = [];

    // True while the keyboard's inputs are queued or on their way for this session.
    private bool keyboardQueued;

    private bool control;

    // Completed while no input is on its way to the sandbox. A queued touch waits on it, however long that takes.
    private TaskCompletionSource idle = NewIdle();

    // The server takes 1 to 20 wheel steps in one scroll.
    private const int MaxWheelSteps = 20;

    // The server takes 1 to 2000 characters in one text.
    private const int MaxTextLength = 2000;

    #endregion

    #region Properties

    public static IReadOnlyList<SandboxKey> Keys { get; } =
    [
        new("Enter", "Enter", ["enter"]),
        new("Tab", "Tab", ["tab"]),
        new("Esc", "Escape", ["escape"]),
        new("Backspace", "Backspace", ["backspace"]),
        new("Left", "Arrow left", ["left"]),
        new("Up", "Arrow up", ["up"]),
        new("Down", "Arrow down", ["down"]),
        new("Right", "Arrow right", ["right"]),
    ];

    public static IReadOnlyList<SandboxKey> Combinations { get; } =
    [
        new("Ctrl+C", "Copy", ["ctrl", "c"]),
        new("Ctrl+V", "Paste", ["ctrl", "v"]),
        new("Ctrl+X", "Cut", ["ctrl", "x"]),
        new("Ctrl+Z", "Undo", ["ctrl", "z"]),
        new("Ctrl+A", "Select all", ["ctrl", "a"]),
        new("Ctrl+L", "Address bar", ["ctrl", "l"]),
        new("Alt+Tab", "Next window", ["alt", "tab"]),
        new("Alt+F4", "Close window", ["alt", "f4"]),
    ];

    public static string ControlLabel => "Control the desktop";

    public static string ZoomLabel => "Zoom";

    public static string PasswordModeLabel => "Type a password";

    public static string EnterAfterLabel => "Press Enter after typing";

    public static string KeysLabel => "Keys";

    public static string CombinationsLabel => "Shortcuts";

    public Guid BotId
    {
        get => botId;
        set
        {
            if (value != botId)
            {
                NewTouchSession();
            }

            Set(ref botId, value);
        }
    }

    public string BotName
    {
        get => botName;
        set => Set(ref botName, value);
    }

    /// <summary>The sandbox as it is now. The picture is read only while it runs. Nothing shows until it is given.</summary>
    public BotSandboxStatus? Status
    {
        get => status;
        set
        {
            status = value;
            ParametersSet();
        }
    }

    /// <summary>
    /// The person holds the screen because the bot asked them to take it over. Take control turns on when the hold
    /// begins and off when it ends, so the person and the bot never both drive the screen.
    /// </summary>
    public bool Held
    {
        get => held;
        set
        {
            held = value;
            ParametersSet();
        }
    }

    public string? ScreenProblem { get; private set; }

    public bool Sending { get; private set; }

    /// <summary>
    /// Whether clicks and keys go to the sandbox. Off, the person only looks. Any change starts a new session of
    /// touches.
    /// </summary>
    public bool Control
    {
        get => control;
        private set
        {
            if (value != control)
            {
                NewTouchSession();
            }

            control = value;
        }
    }

    public bool PasswordMode { get; private set; }

    public bool EnterAfter
    {
        get => enterAfter;
        set => Set(ref enterAfter, value);
    }

    public string Typed
    {
        get => typed;
        set => Set(ref typed, value);
    }

    /// <summary>The screen as the server last sent it, as PNG bytes. Null until one has come.</summary>
    public byte[]? Picture { get; private set; }

    public int PictureWidth { get; private set; } = 1024;

    public int PictureHeight { get; private set; } = 768;

    /// <summary>Where the next keyboard click lands, in the sandbox's own pixels.</summary>
    public (int X, int Y) PointerAt { get; private set; } = (512, 384);

    public ScreenZoom Zoom { get; private set; } = ScreenZoom.Fit;

    /// <summary>
    /// The picture is fetched only while someone can see it and the sandbox runs, or the person asked for it to be
    /// started or resumed: looking alone never resumes a paused one or makes a missing one.
    /// </summary>
    public bool WatchesScreen => visible && status is { Desktop: true } && (waking || status.State is "running");

    public bool DesktopReady => status is { Desktop: true, State: "running" } && Picture is not null;

    public string? ScreenNote => waking || status is null ? null : status.State switch
    {
        "none" when status.StartFailed => "The last start of this sandbox did not finish. Start it here to see why.",
        "none" => "No sandbox yet. It starts when the bot first uses it.",
        "paused" => "The sandbox is paused and its files are kept. Resume it to see the screen.",
        "replacing" => "The old sandbox is being taken down. A new one starts on its next use.",
        "starting" => "The sandbox is starting. The screen shows once it runs.",
        _ => SandboxWords.NoScreen(status),
    };

    /// <summary>
    /// The one button that brings the screen up, named for what it does, when a tap is what is missing: no sandbox
    /// yet, a paused one, or one left starting after the person's own start failed.
    /// </summary>
    public string? WakeLabel => (waking || status is not { Desktop: true }) ? null : status.State switch
    {
        "none" => "Start the sandbox",
        "paused" => "Resume the sandbox",
        "starting" when wakeFailed => "Try again",
        _ => null,
    };

    public string WakingWords => status?.State is "paused"
        ? "Resuming the sandbox."
        : "Starting the sandbox. A new one can take a minute.";

    /// <summary>What is said while no picture shows yet and one is on its way. Null when nothing is on its way.</summary>
    public string? ProgressNote => !DesktopReady && WatchesScreen && ScreenProblem is null
        ? waking ? WakingWords : "Getting the screen."
        : null;

    public string ControlWords => Control
        ? TouchWords ?? "Clicks and keys go to the sandbox."
        : "View only. Click the screen to take control.";

    /// <summary>What a finger on the picture is doing, while it is worth hearing once. Null otherwise.</summary>
    public string? TouchWords { get; private set; }

    /// <summary>How touch drives the screen, said under the picture on a touch device while in control.</summary>
    public static string TouchHelp =>
        "Tap to click. Hold still, then lift, to right-click. Press and move to drag. Two fingers scroll or zoom.";

    /// <summary>Said once, when a finger has rested long enough that lifting it right-clicks.</summary>
    public static string LongPressWords => "Lift to right-click.";

    /// <summary>Said once, when a drag starts. The window or the text moves when the finger lifts.</summary>
    public static string DragWords => "Dragging. Lift to let go there.";

    /// <summary>The most touches that may wait for the sandbox before more are turned away in words.</summary>
    public const int MaxTouchesWaiting = 8;

    /// <summary>Said while the person drives the screen and the bot works: both may use the same desktop.</summary>
    public string? WorkingNote => DesktopReady && Control && status is { BotWorking: true }
        ? $"{BotName} has an active run and may use the same desktop."
        : null;

    public string TypeAction => PasswordMode ? "Type password" : EnterAfter ? "Type and press Enter" : "Type text";

    public string TypeLabel => PasswordMode ? "Password" : "Text to type";

    public string TypeHint => PasswordMode
        ? "Focus the remote password prompt first. This sends the password without pressing Enter. The sandbox is shared with the bot."
        : "Text goes to the focused window in the sandbox.";

    public bool CanType => !Sending && Typed.Length > 0;

    public string PointerWords => $"The pointer is at {PointerAt.X}, {PointerAt.Y} of {PictureWidth} by {PictureHeight}.";

    /// <summary>The picture's accessible name while the person drives the screen.</summary>
    public string ControlPictureName =>
        $"{BotName}'s sandbox screen. Click or tap the desktop, and type as you would there. Ctrl+Alt with the arrow keys moves the pointer, and Ctrl+Alt+Enter clicks.";

    /// <summary>The picture's accessible name while the person only looks.</summary>
    public string ViewPictureName =>
        $"{BotName}'s sandbox screen, as it was a moment ago. It refreshes on its own while it is shown.";

    /// <summary>The name of the enlarged picture, which takes the focus so the arrow keys can move the view.</summary>
    public static string EnlargedName => "Enlarged screen. Arrow keys move the view.";

    private Guid SpaceId => session.Space?.Id ?? throw new InvalidOperationException("A signed-in person always has a space.");

    /// <summary>
    /// Raised after the person started or resumed the sandbox here, or tried to, so whatever shows the screen reads
    /// the state again at once instead of on its timer.
    /// </summary>
    public event Func<Task>? SandboxChanged;

    /// <summary>Raised after text was sent: the text field keeps the focus, so the on-screen keyboard stays up for the next line.</summary>
    public event Action? KeepTyping;

    #endregion

    #region Interface Implementations

    public async ValueTask DisposeAsync() => await Stop();

    #endregion

    #region Watching

    /// <summary>Begins refreshing the picture. Called when the screen is shown.</summary>
    public void Start()
    {
        if (watching is not null)
        {
            return;
        }

        stopping = new();
        watching = Watch(stopping.Token);
    }

    /// <summary>Ends the refresh. Called when the screen goes away.</summary>
    public async Task Stop()
    {
        if (stopping is not { } stop)
        {
            return;
        }

        stopping = null;
        NewTouchSession();
        await stop.CancelAsync();

        // Closing never fails because of how the refresh ended: the screen is going away either way.
        if (watching is not null)
        {
            try
            {
                await watching;
            }
            catch (Exception ended)
            {
                logger.LogDebug(ended, "The sandbox picture's refresh ended with a failure as it closed");
            }
        }

        watching = null;
        stop.Dispose();
    }

    /// <summary>Called when the app is hidden or shown again.</summary>
    public void VisibilityChanged(bool shown)
    {
        visible = shown;
        Changed();
    }

    /// <summary>
    /// The person asks for the sandbox: the next picture is fetched at once, and asking for it makes a missing sandbox
    /// and resumes a paused one.
    /// </summary>
    public void Wake()
    {
        (waking, wakeFailed, ScreenProblem, failures) = (true, false, null, 0);
        soon.TrySetResult();
        Changed();
    }

    private void ParametersSet()
    {
        if (status is null)
        {
            Changed();
            return;
        }

        if (held != heldSeen)
        {
            (heldSeen, Control) = (held, held);
        }

        if (status.State is "running")
        {
            (waking, wakeFailed) = (false, false);
        }
        else if (!waking)
        {
            if (Picture is not null)
            {
                (ScreenProblem, failures) = (null, 0);
            }

            Picture = null;
            typed = string.Empty;
            PasswordMode = false;
            Control = held;

            // With no running sandbox there is nothing to send a touch to: those still queued go nowhere.
            NewTouchSession();
        }

        Changed();
    }

    private async Task Watch(CancellationToken stop)
    {
        while (!stop.IsCancellationRequested)
        {
            if (WatchesScreen && !Sending)
            {
                await RefreshPicture(stop);
            }

            if (!await WaitForNextPicture(stop))
            {
                return;
            }
        }
    }

    /// <summary>
    /// Waits the usual time for the next picture, or, once a person has sent something, only as long as the sandbox
    /// takes to draw it. Pictures are fetched one at a time by this loop alone, so inputs in quick succession never
    /// pile up requests: one is in flight at most, and one more is due after it.
    /// </summary>
    private async Task<bool> WaitForNextPicture(CancellationToken stop)
    {
        var sent = soon.Task;
        var next = Task.Delay(SandboxWords.NextPictureAfter(failures, driving: Control), time, stop);

        if (await Task.WhenAny(next, sent) == sent)
        {
            soon = NewSoon();
            next = Task.Delay(SandboxWords.PictureAfterInput, time, stop);
        }

        try
        {
            await next;
            return true;
        }
        catch (OperationCanceledException stopped)
        {
            logger.LogDebug(stopped, "The sandbox screen stopped refreshing");
            return false;
        }
    }

    private static TaskCompletionSource NewSoon() => new(TaskCreationOptions.RunContinuationsAsynchronously);

    private async Task RefreshPicture(CancellationToken stop)
    {
        // The first picture after the person asked for the sandbox: whatever shows the screen reads the state again
        // once it has come or failed, since it has just changed.
        var woke = waking && Picture is null;

        try
        {
            var png = await api.GetBotSandboxScreen(SpaceId, BotId, wake: woke, stop);
            if (!woke && status?.State is not "running")
            {
                return;
            }

            (PictureWidth, PictureHeight) = SizeOf(png) ?? throw new InvalidDataException("The screen's answer was not a PNG picture.");
            Picture = png;
            (ScreenProblem, failures) = (null, 0);
        }
        catch (OperationCanceledException stopped) when (stop.IsCancellationRequested)
        {
            logger.LogDebug(stopped, "The screen closed while the sandbox picture was being fetched");
            return;
        }
        catch (Exception exception)
        {
            if (!woke && status?.State is not "running")
            {
                return;
            }

            // Whatever goes wrong with one picture, it says so and the next one still comes, later each time: only
            // closing the screen ends the refresh.
            logger.Log(
                Failures.IsReportable(exception) ? LogLevel.Information : LogLevel.Warning,
                exception,
                "The sandbox screen could not be fetched");
            if (woke)
            {
                // A start that failed is not tried again on its own: each try asks the provider for a sandbox. The
                // person reads why, and the button is there for another try.
                (waking, wakeFailed) = (false, true);
                ScreenProblem = Failures.Sentence(exception);
            }
            else
            {
                failures++;
                ScreenProblem = $"{Failures.Sentence(exception)} The screen is tried again shortly.";
            }
        }

        Changed();

        if (woke)
        {
            await TellSandboxChanged();
        }
    }

    private async Task TellSandboxChanged()
    {
        foreach (var told in SandboxChanged?.GetInvocationList().Cast<Func<Task>>() ?? [])
        {
            await told();
        }
    }

    /// <summary>The width and height a PNG says it has, from its header.</summary>
    private static (int Width, int Height)? SizeOf(byte[] png) =>
        png.Length >= 24 && png[12] == 'I' && png[13] == 'H' && png[14] == 'D' && png[15] == 'R'
            ? (BinaryPrimitives.ReadInt32BigEndian(png.AsSpan(16)), BinaryPrimitives.ReadInt32BigEndian(png.AsSpan(20))) is var (width, height) && width > 0 && height > 0
                ? (width, height)
                : null
            : null;

    #endregion

    #region Taking Control

    public void SetControl(bool on)
    {
        Control = on;
        if (!on && PasswordMode)
        {
            SetPasswordMode(false);
        }

        // A new session of touches: a drag that was held goes nowhere (nothing was pressed in the sandbox), and a touch
        // still queued from before is not sent.
        NewTouchSession();
        Changed();
    }

    public void SetPasswordMode(bool on)
    {
        typed = string.Empty;
        PasswordMode = on;
        Changed();
    }

    /// <summary>
    /// A click or a tap on the picture: it clicks the sandbox pixel under it. <paramref name="offsetX"/> and
    /// <paramref name="offsetY"/> are from the top left corner of the picture's frame, which was
    /// <paramref name="shownWidth"/> by <paramref name="shownHeight"/> when it was tapped.
    /// </summary>
    public Task Tap(double offsetX, double offsetY, double shownWidth, double shownHeight)
    {
        var (width, height) = shownWidth > 0 && shownHeight > 0 ? (shownWidth, shownHeight) : (PictureWidth, PictureHeight);
        PointerAt = ScreenPoint.FromShown(offsetX, offsetY, width, height, PictureWidth, PictureHeight, Zoom);
        return ClickAtPointer();
    }

    /// <summary>A click made with the keyboard: it clicks where the keyboard put the pointer.</summary>
    public Task ClickAtPointer() => Send(new SandboxInputRequest(
        "click",
        X: PointerAt.X,
        Y: PointerAt.Y,
        Button: "left",
        Twice: false));

    /// <summary>
    /// A click of the mouse on the picture, with the button the person pressed: it clicks the sandbox pixel under it,
    /// twice when it was the second click of a double click. It waits its turn behind what was sent before it.
    /// </summary>
    public void Click(double offsetX, double offsetY, double shownWidth, double shownHeight, bool right, bool twice)
    {
        var at = ScreenPoint.FromShown(offsetX, offsetY, shownWidth, shownHeight, PictureWidth, PictureHeight, Zoom);
        Queue(to => ClickAt(to, at, right ? "right" : "left", twice));
    }

    /// <summary>
    /// The mouse wheel over the picture: it turns the sandbox's wheel under the mouse, <paramref name="steps"/> up
    /// when above zero and down when below. Steps that arrive while a scroll is on its way go together in the next.
    /// </summary>
    public void Wheel(int steps, double offsetX, double offsetY, double shownWidth, double shownHeight)
    {
        if (steps != 0 && Control)
        {
            Turn(steps, ScreenPoint.FromShown(offsetX, offsetY, shownWidth, shownHeight, PictureWidth, PictureHeight, Zoom));
        }
    }

    /// <summary>
    /// A character typed on the keyboard while the picture has the focus: it is typed in the sandbox. Characters that
    /// arrive while something is on its way go together as one text, in the order they were typed.
    /// </summary>
    public void TypeCharacter(char character)
    {
        if (!Control || !DesktopReady)
        {
            return;
        }

        if (keyboard is [.., { Kind: "type", Text: { Length: < MaxTextLength } before }])
        {
            keyboard[^1] = new("type", Text: $"{before}{character}");
        }
        else
        {
            keyboard.Add(new("type", Text: character.ToString()));
        }

        QueueKeyboard();
    }

    /// <summary>
    /// A key or a chord pressed on the keyboard while the picture has the focus: it is pressed in the sandbox, after
    /// whatever was typed before it.
    /// </summary>
    public void PressKeys(IReadOnlyList<string> pressed)
    {
        if (!Control || !DesktopReady)
        {
            return;
        }

        keyboard.Add(new("key", Keys: pressed));
        QueueKeyboard();
    }

    /// <summary>An arrow key moves the pointer, and the view with it. True when the key was one that moves it.</summary>
    public bool MovePointer(string key, bool far)
    {
        if (ScreenPoint.Move(PointerAt, key, far, PictureWidth, PictureHeight) is not { } moved)
        {
            return false;
        }

        PointerAt = moved;
        var (x, y) = ScreenPoint.Share(PointerAt, PictureWidth, PictureHeight);
        Zoom = Zoom.Showing(x, y);
        Changed();
        return true;
    }

    /// <summary>
    /// Types the text and, with Press Enter after typing on, presses Enter after it, so a command is one action. The field
    /// clears and keeps the focus, so the on-screen keyboard stays up for the next line.
    /// </summary>
    public async Task TypeText()
    {
        if (typed.Length == 0 || Sending)
        {
            return;
        }

        if (PasswordMode)
        {
            var password = typed;
            typed = string.Empty;
            await Send(new SandboxInputRequest("password", Text: password));
            KeepTyping?.Invoke();
            return;
        }

        if (await Send(new SandboxInputRequest("type", Text: typed)))
        {
            typed = string.Empty;
            Changed();

            if (enterAfter)
            {
                await Send(new SandboxInputRequest("key", Keys: ["enter"]));
            }
        }

        KeepTyping?.Invoke();
    }

    public Task<bool> Press(IReadOnlyList<string> pressed) => Send(new SandboxInputRequest("key", Keys: pressed));

    /// <summary>
    /// Sends one input, then shows the screen it left, so the person sees what it did. A touch names the space and bot
    /// it was made for, and is refused when the screen no longer shows them.
    /// </summary>
    private async Task<bool> Send(SandboxInputRequest input, TouchTarget? to = null)
    {
        if (!DesktopReady || Sending || !Control)
        {
            return false;
        }

        if (to is { } target && target != CurrentTarget)
        {
            return false;
        }

        var (space, bot) = to is { } given ? (given.Space, given.Bot) : (SpaceId, BotId);

        Sending = true;
        ScreenProblem = null;
        var sent = false;
        Changed();

        idle = new(TaskCreationOptions.RunContinuationsAsynchronously);

        try
        {
            await api.SendBotSandboxInput(space, bot, input);
            sent = true;
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogInformation(exception, "An input to the sandbox was refused");
            ScreenProblem = Failures.Sentence(exception, "Check that the server is running.");
        }
        finally
        {
            // Whatever happened, the screen takes input again, and a touch waiting for this one goes on.
            Sending = false;
            idle.TrySetResult();
        }

        if (sent)
        {
            soon.TrySetResult();
        }

        Changed();
        return sent;
    }

    #endregion

    #region Touch

    /// <summary>
    /// What a gesture on the picture sends, in order. Places are on the frame, which was
    /// <paramref name="shownWidth"/> by <paramref name="shownHeight"/>. A tap clicks, a long
    /// press right-clicks, a drag goes as one drag request when the finger lifts (this server shows still pictures,
    /// so nothing streams), and wheel steps
    /// go together in one scroll. While a drag is held the pointer follows the finger, so the person sees where it
    /// will land.
    /// </summary>
    public void Touch(IReadOnlyList<ScreenTouch> gesture, double shownWidth, double shownHeight)
    {
        foreach (var touch in gesture)
        {
            var at = ScreenPoint.FromShown(
                touch.X, touch.Y, shownWidth, shownHeight, PictureWidth, PictureHeight, Zoom);
            Touch(touch.Kind, at);
        }
    }

    /// <summary>Says, once, that lifting the finger now right-clicks. Null takes the words away.</summary>
    public void LongPressReady(bool ready) => SayTouch(ready ? LongPressWords : null);

    private void Touch(ScreenTouchKind kind, (int X, int Y) at)
    {
        switch (kind)
        {
            case ScreenTouchKind.Tap:
                Queue(to => ClickAt(to, at, "left", twice: false));
                break;
            case ScreenTouchKind.LongPress:
                Queue(to => ClickAt(to, at, "right", twice: false));
                break;
            case ScreenTouchKind.Press:
                dragFrom = at;
                PointerAt = at;
                SayTouch(DragWords);
                break;
            case ScreenTouchKind.Drag:
                PointerAt = at;
                Changed();
                break;
            case ScreenTouchKind.Release:
                Release(at);
                break;
            case ScreenTouchKind.ScrollUp or ScreenTouchKind.ScrollDown:
                Turn(kind is ScreenTouchKind.ScrollUp ? 1 : -1, at);
                break;
        }
    }

    private void Release((int X, int Y) at)
    {
        SayTouch(null);
        if (dragFrom is not { } from)
        {
            return;
        }

        dragFrom = null;
        PointerAt = at;
        if (from != at)
        {
            var drag = new SandboxInputRequest("drag", X: from.X, Y: from.Y, Button: "left", X2: at.X, Y2: at.Y);
            Queue(to => Send(drag, to));
        }
    }

    // Steps that arrive while one scroll is queued or on its way go with it, so a fast swipe is one request.
    private void Turn(int step, (int X, int Y) at)
    {
        wheel += step;
        wheelAt = at;
        if (wheelQueued)
        {
            return;
        }

        // The flag is set before the scroll is queued: the queue may run it to the end at once, and the scroll then
        // clears the flag itself.
        wheelQueued = true;
        if (!Queue(SendWheel))
        {
            (wheel, wheelQueued) = (0, false);
        }
    }

    private async Task<bool> SendWheel(TouchTarget to)
    {
        var mine = touchSession;

        try
        {
            while (wheel != 0)
            {
                var steps = Math.Clamp(wheel, -MaxWheelSteps, MaxWheelSteps);
                var at = wheelAt;
                var scroll = new SandboxInputRequest(
                    "scroll",
                    Direction: steps > 0 ? "up" : "down",
                    Amount: Math.Abs(steps),
                    X: at.X,
                    Y: at.Y);
                var sent = await Send(scroll, to);

                // An answer that arrives after the session ended belongs to no count now.
                if (mine != touchSession)
                {
                    return sent;
                }

                if (!sent)
                {
                    wheel = 0;
                    return false;
                }

                wheel -= steps;
            }

            return true;
        }
        finally
        {
            if (mine == touchSession)
            {
                wheelQueued = false;
            }
        }
    }

    private void QueueKeyboard()
    {
        if (keyboardQueued)
        {
            return;
        }

        keyboardQueued = true;
        if (!Queue(SendKeyboard))
        {
            keyboard.Clear();
            keyboardQueued = false;
        }
    }

    private async Task<bool> SendKeyboard(TouchTarget to)
    {
        var mine = touchSession;

        try
        {
            while (keyboard.Count > 0)
            {
                var next = keyboard[0];
                keyboard.RemoveAt(0);
                var sent = await Send(next, to);
                if (mine != touchSession)
                {
                    return sent;
                }

                if (!sent)
                {
                    keyboard.Clear();
                    return false;
                }
            }

            return true;
        }
        finally
        {
            if (mine == touchSession)
            {
                keyboardQueued = false;
            }
        }
    }

    private Task<bool> ClickAt(TouchTarget to, (int X, int Y) at, string button, bool twice)
    {
        PointerAt = at;
        return Send(new SandboxInputRequest("click", X: at.X, Y: at.Y, Button: button, Twice: twice), to);
    }

    // One touch at a time, after the one before has been answered, so a drag never overtakes the tap before it. A touch
    // belongs to the session it was made in. False when it was turned away because too many wait.
    private bool Queue(Func<TouchTarget, Task<bool>> send)
    {
        // A touch is for the space and the bot on the screen when it was made, and only ever goes there.
        if (session.Space?.Id is not { } space)
        {
            return false;
        }

        if (touchesWaiting >= MaxTouchesWaiting)
        {
            ScreenProblem = "The sandbox has not caught up with your touches yet. Wait a moment, then try again.";
            Changed();
            return false;
        }

        touchesWaiting++;
        touches = After(touches, touchSession, new(space, BotId), send);
        return true;
    }

    private async Task After(Task before, int madeIn, TouchTarget to, Func<TouchTarget, Task<bool>> send)
    {
        try
        {
            await before.ConfigureAwait(
                ConfigureAwaitOptions.ContinueOnCapturedContext | ConfigureAwaitOptions.SuppressThrowing);

            // A key or a button may have its own request on the way: the touch waits for it, never drops.
            while (Sending)
            {
                await idle.Task;
            }

            // A touch is sent only in the session it was made in, to the space and bot it was made for, while the
            // person still drives the screen. Moving to another space or bot drops it.
            if (madeIn == touchSession && to == CurrentTarget && Control)
            {
                await send(to);
            }
        }
        catch (Exception exception)
        {
            // A failure nobody expected ends this touch only; the touches after it still go.
            logger.LogWarning(exception, "A touch could not be sent to the sandbox");
            ScreenProblem = "A touch could not be sent to the sandbox. Try it again.";
            Changed();
        }
        finally
        {
            touchesWaiting--;
        }
    }

    private void NewTouchSession()
    {
        touchSession++;
        (dragFrom, wheel, wheelQueued, keyboardQueued, TouchWords) = (null, 0, false, false, null);
        keyboard.Clear();
    }

    /// <summary>Completes when every touch queued so far has been sent or dropped. For tests.</summary>
    internal Task TouchesSent() => touches;

    private static TaskCompletionSource NewIdle()
    {
        var done = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        done.TrySetResult();
        return done;
    }

    private void SayTouch(string? words)
    {
        if (TouchWords != words)
        {
            TouchWords = words;
            Changed();
        }
    }

    #endregion

    #region Zoom

    public void ZoomIn() => Show(Zoom.ZoomedIn());

    public void ZoomOut() => Show(Zoom.ZoomedOut());

    public void FitScreen() => Show(ScreenZoom.Fit);

    /// <summary>An arrow key moves the enlarged view. True when the key was one that moves it.</summary>
    public bool PanView(string key, bool far)
    {
        if (Zoom.Moved(key, far) is not { } moved)
        {
            return false;
        }

        Show(moved);
        return true;
    }

    /// <summary>Called when a pinch or a drag has enlarged or moved the picture.</summary>
    public void ViewChanged(double scale, double x, double y) => Show(new ScreenZoom(scale, x, y).Clamped());

    private void Show(ScreenZoom view)
    {
        Zoom = view;
        Changed();
    }

    #endregion

    #region Private Methods

    private void Set<T>(ref T field, T value)
    {
        if (!EqualityComparer<T>.Default.Equals(field, value))
        {
            field = value;
            Changed();
        }
    }

    /// <summary>Whatever shows this model reads all of it again: one change can alter many of its sentences.</summary>
    private void Changed() => OnPropertyChanged(string.Empty);

    #endregion

    #region Targets

    // The space and the bot the screen shows now, which a queued touch must still match to be sent.
    private TouchTarget? CurrentTarget => session.Space?.Id is { } space ? new(space, BotId) : null;

    /// <summary>The space and the bot a touch was made for.</summary>
    private readonly record struct TouchTarget(Guid Space, Guid Bot);

    #endregion
}
