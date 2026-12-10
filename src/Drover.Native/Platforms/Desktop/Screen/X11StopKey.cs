namespace Drover.Native.Platform;

/// <summary>
/// Esc as the stop key on an X11 desktop: a passive grab of the key on the root window, held only while a bot holds
/// the screen. One thread owns a display connection of its own and makes every call on it, because the library's
/// calls on one connection must not cross threads. Whether the desktop lets this app have the key is found out once,
/// at the start, and the key is let go again at once. A Wayland session has no such grab, so the card names Pause
/// only there (docs/architecture/22-your-own-computer.md, "Stopping").
/// </summary>
internal sealed class X11StopKey : IStopKey
{
    #region Private Fields

    private static readonly Lock errors = new();

    private static int lastError;

    private readonly ManualResetEventSlim started = new();

    private readonly AutoResetEvent changed = new(false);

    private readonly Thread thread;

    private readonly ILogger logger;

    private readonly string? displayName;

    private IntPtr display;

    private IntPtr root;

    // Where the library writes the next event; only the thread that owns the key reads it.
    private IntPtr happened;

    private int keycode;

    private bool held;

    private volatile bool wanted;

    private int disposed;

    #endregion

    #region Constants

    /// <summary>How often the grabbed key is looked for while a bot holds the screen.</summary>
    public static readonly TimeSpan LookEvery = TimeSpan.FromSeconds(0.03);

    private const ulong EscapeKeysym = 0xff1b;

    private const int KeyPress = 2;

    private const int GrabModeAsync = 1;

    // Caps Lock and Num Lock are modifiers to the server, so the key is grabbed with each of them down as well.
    private const uint LockMask = 1 << 1;

    private const uint Mod2Mask = 1 << 4;

    private static readonly uint[] modifiers = [0, LockMask, Mod2Mask, LockMask | Mod2Mask];

    // The largest event the library writes: 24 longs.
    private const int EventSize = 24 * sizeof(long);

    #endregion

    #region Constructors

    /// <param name="logger">Where the kind of a failure is written.</param>
    /// <param name="displayName">The display to open. With none given, the one this session names.</param>
    public X11StopKey(ILogger logger, string? displayName = null)
    {
        this.logger = logger;
        this.displayName = displayName;
        thread = new Thread(Listen) { IsBackground = true, Name = "Drover stop key" };
        thread.Start();
        started.Wait();
    }

    #endregion

    #region Interface Implementations

    public bool Works { get; private set; }

    public Action? Pressed { get; set; }

    public void Hold(bool held)
    {
        if (disposed == 0 && Works)
        {
            wanted = held;
            changed.Set();
        }
    }

    public void Dispose()
    {
        if (Interlocked.Exchange(ref disposed, 1) != 0)
        {
            return;
        }

        changed.Set();
        thread.Join(TimeSpan.FromSeconds(2));
        started.Dispose();
        changed.Dispose();
    }

    #endregion

    #region The Thread That Owns The Key

    private void Listen()
    {
        try
        {
            Works = Open();
        }
        catch (Exception exception) when (exception is DllNotFoundException or EntryPointNotFoundException)
        {
            logger.LogInformation("This computer has no X11 library ({Kind}), so the card names Pause only.", exception.GetType().Name);
        }

        started.Set();

        if (!Works)
        {
            return;
        }

        while (disposed == 0)
        {
            if (wanted != held)
            {
                held = wanted ? Grab() : LetGo();
            }

            if (!held)
            {
                changed.WaitOne();
                continue;
            }

            Read();
            changed.WaitOne(LookEvery);
        }

        if (held)
        {
            LetGo();
        }

        XCloseDisplay(display);
        Marshal.FreeHGlobal(happened);
    }

    // Whether the server lets this app have the key is found out once, here, and the key is let go at once.
    private bool Open()
    {
        display = XOpenDisplay(displayName);

        if (display == IntPtr.Zero)
        {
            logger.LogInformation("No X11 display could be opened, so the card names Pause only.");
            return false;
        }

        root = XDefaultRootWindow(display);
        keycode = XKeysymToKeycode(display, EscapeKeysym);

        if (keycode == 0 || !Grab())
        {
            logger.LogInformation("The X11 server did not let Esc be grabbed as the stop key, so the card names Pause only.");
            XCloseDisplay(display);
            return false;
        }

        LetGo();
        happened = Marshal.AllocHGlobal(EventSize);
        return true;
    }

    // A grab another program already holds is an error the library would end the process for, so for the length of
    // the grab this app's own handler stands in, and the one that was there is put back.
    private bool Grab()
    {
        lock (errors)
        {
            lastError = 0;
            var before = XSetErrorHandler(onError);

            foreach (var modifier in modifiers)
            {
                XGrabKey(display, keycode, modifier, root, 0, GrabModeAsync, GrabModeAsync);
            }

            XSync(display, 0);
            PutBackErrorHandler(before);

            if (lastError == 0)
            {
                return true;
            }
        }

        LetGo();
        return false;
    }

    private bool LetGo()
    {
        lock (errors)
        {
            var before = XSetErrorHandler(onError);

            foreach (var modifier in modifiers)
            {
                XUngrabKey(display, keycode, modifier, root);
            }

            XSync(display, 0);
            PutBackErrorHandler(before);
        }

        return false;
    }

    private void Read()
    {
        var pressed = false;

        while (XPending(display) > 0)
        {
            XNextEvent(display, happened);
            pressed |= Marshal.ReadInt32(happened) == KeyPress;
        }

        if (pressed)
        {
            Press();
        }
    }

    private void Press()
    {
        try
        {
            Pressed?.Invoke();
        }
        catch (Exception failure) when (failure is InvalidOperationException or ObjectDisposedException)
        {
            logger.LogError("Stopping the bot from the stop key failed: {Failure}", failure.GetType().Name);
        }
    }

    #endregion

    #region X11

    private delegate int ErrorHandler(IntPtr display, IntPtr error);

    // Kept for the life of the process, so the library never calls a handler that was collected.
    private static readonly ErrorHandler onError = OnError;

    private static int OnError(IntPtr display, IntPtr error)
    {
        lastError = 1;
        return 0;
    }

    [DllImport("libX11.so.6", CharSet = CharSet.Ansi, BestFitMapping = false, ThrowOnUnmappableChar = true)]
    private static extern IntPtr XOpenDisplay(string? name);

    [DllImport("libX11.so.6")]
    private static extern void XCloseDisplay(IntPtr display);

    [DllImport("libX11.so.6")]
    private static extern IntPtr XDefaultRootWindow(IntPtr display);

    [DllImport("libX11.so.6")]
    private static extern byte XKeysymToKeycode(IntPtr display, ulong keysym);

    [DllImport("libX11.so.6")]
    private static extern void XGrabKey(IntPtr display, int keycode, uint modifiers, IntPtr window, int ownerEvents, int pointerMode, int keyboardMode);

    [DllImport("libX11.so.6")]
    private static extern void XUngrabKey(IntPtr display, int keycode, uint modifiers, IntPtr window);

    [DllImport("libX11.so.6")]
    private static extern void XSync(IntPtr display, int discard);

    [DllImport("libX11.so.6")]
    private static extern int XPending(IntPtr display);

    [DllImport("libX11.so.6")]
    private static extern void XNextEvent(IntPtr display, IntPtr happened);

    [DllImport("libX11.so.6")]
    private static extern IntPtr XSetErrorHandler(ErrorHandler handler);

    [DllImport("libX11.so.6", EntryPoint = "XSetErrorHandler")]
    private static extern IntPtr PutBackErrorHandler(IntPtr handler);

    #endregion
}
