namespace Drover.Native.Platform;

/// <summary>
/// Esc as the key that stops a bot, wherever the keyboard is. It is registered with the system only while a bot holds
/// the screen, so at every other time Esc is every app's own key. It learns that Esc was pressed and nothing else:
/// no other key reaches it (docs/architecture/22-your-own-computer.md, "The person always wins").
/// </summary>
internal interface IStopKey : IDisposable
{
    /// <summary>True when the system let this app register the key, so the card may name it.</summary>
    bool Works { get; }

    /// <summary>What a press calls. Set before the key is first held.</summary>
    Action? Pressed { get; set; }

    /// <summary>A bot took the screen, or let it go: the key is registered in between and at no other time.</summary>
    void Hold(bool held);
}


/// <summary>
/// The stop key on Windows: <c>RegisterHotKey</c> for Esc on a thread of its own, which is the thread Windows posts
/// the press to. While it is registered Windows hands Esc to this app and to no other, which is why it is let go the
/// moment the bot stops.
/// </summary>
internal sealed class WindowsStopKey : IStopKey
{
    #region Private Fields

    private readonly ManualResetEventSlim started = new();

    private readonly Thread thread;

    private readonly ILogger logger;

    private uint threadId;

    private bool registered;

    private int disposed;

    #endregion

    #region Constants

    private const int HotKeyId = 0x4452;

    private const uint ModNoRepeat = 0x4000;

    private const uint VirtualKeyEscape = 0x1B;

    private const uint MessageHotKey = 0x0312;

    private const uint MessageQuit = 0x0012;

    private const uint MessageHold = 0x8001;

    private const uint MessageLetGo = 0x8002;

    #endregion

    #region Constructors

    public WindowsStopKey(ILogger logger)
    {
        this.logger = logger;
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
            PostThreadMessage(threadId, held ? MessageHold : MessageLetGo, IntPtr.Zero, IntPtr.Zero);
        }
    }

    public void Dispose()
    {
        if (Interlocked.Exchange(ref disposed, 1) != 0)
        {
            return;
        }

        PostThreadMessage(threadId, MessageQuit, IntPtr.Zero, IntPtr.Zero);
        thread.Join(TimeSpan.FromSeconds(2));
        started.Dispose();
    }

    #endregion

    #region The Thread That Owns The Key

    private void Listen()
    {
        threadId = GetCurrentThreadId();

        // Whether the system lets this app have the key is found out once, here, and the key is let go at once.
        Works = RegisterHotKey(IntPtr.Zero, HotKeyId, ModNoRepeat, VirtualKeyEscape);

        if (Works)
        {
            UnregisterHotKey(IntPtr.Zero, HotKeyId);
        }
        else
        {
            logger.LogInformation("Windows did not let Esc be registered as the stop key, so the card names Pause only.");
        }

        // The first read makes the thread's queue, so a message posted after this point is kept.
        PeekMessage(out _, IntPtr.Zero, 0, 0, 0);
        started.Set();

        while (GetMessage(out var message, IntPtr.Zero, 0, 0) > 0)
        {
            switch (message.Message)
            {
                case MessageHold when !registered:
                    registered = RegisterHotKey(IntPtr.Zero, HotKeyId, ModNoRepeat, VirtualKeyEscape);
                    break;
                case MessageLetGo when registered:
                    UnregisterHotKey(IntPtr.Zero, HotKeyId);
                    registered = false;
                    break;
                case MessageHotKey when message.WParam == HotKeyId:
                    Press();
                    break;
            }
        }

        if (registered)
        {
            UnregisterHotKey(IntPtr.Zero, HotKeyId);
        }
    }

    private void Press()
    {
        try
        {
            Pressed?.Invoke();
        }
        catch (Exception failure)
        {
            // The thread that owns the key must outlive whatever the stop does.
            logger.LogError("Stopping the bot from the stop key failed: {Failure}", failure.GetType().Name);
        }
    }

    #endregion

    #region Windows

    [DllImport("user32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool RegisterHotKey(IntPtr window, int id, uint modifiers, uint key);

    [DllImport("user32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool UnregisterHotKey(IntPtr window, int id);

    [DllImport("user32.dll", SetLastError = true)]
    private static extern int GetMessage(out ThreadMessage message, IntPtr window, uint first, uint last);

    [DllImport("user32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool PeekMessage(out ThreadMessage message, IntPtr window, uint first, uint last, uint remove);

    [DllImport("user32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool PostThreadMessage(uint thread, uint message, IntPtr wParam, IntPtr lParam);

    [DllImport("kernel32.dll")]
    private static extern uint GetCurrentThreadId();

    #endregion

    #region Nested Types

    [StructLayout(LayoutKind.Sequential)]
    private struct ThreadMessage
    {
        #region Layout

        public IntPtr Window;

        public uint Message;

        public IntPtr WParam;

        public IntPtr LParam;

        public uint Time;

        public int X;

        public int Y;

        #endregion
    }

    #endregion
}
