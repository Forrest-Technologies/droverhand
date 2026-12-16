namespace Drover.Connector;

/// <summary>
/// Every screen job on this computer passes through here, whichever space's connector claimed it, so a host makes one
/// and hands it to each <see cref="ConnectorLoop"/>. It holds what belongs to the computer: the one screen session and
/// the conversation that holds it, Pause, and "Let bots take over the screen". Before <see cref="IScreen"/> is called it
/// checks the job again, whatever the server sent: the window was listed in this session, the point is inside the
/// last picture of that window, the keys are from the fixed list and the text is within the limit, the app, the keys
/// and the text are none that <see cref="ScreenLimits"/> refuses, and the person said yes to the app. A job for a
/// paused screen, or from a conversation that does not hold the session, never reaches the screen. What the screen shows comes
/// back as data and is never read here. Neither a picture nor typed text is logged or written anywhere.
/// </summary>
/// <param name="screen">The computer's screen, as the desktop app supplies it.</param>
/// <param name="logger">Where the kind of a failure is written, never what was typed or shown.</param>
/// <param name="clock">The clock a session's end is read from.</param>
/// <param name="always">The apps the person always allows. With none given, nothing is kept past this process.</param>
/// <param name="ask">
/// Shows the person the prompt for an app and answers with their choice, however long they take. With none given no
/// app can be allowed, so every action is refused in words.
/// </param>
/// <param name="limits">What this computer refuses whatever is asked. With none given, its own system's limits.</param>
/// <param name="answerWait">
/// How long an action waits for its person's answer to the prompt it opened before it is answered that the yes is
/// still needed. With none given, <see cref="AnswerWait"/>. Zero answers at once.
/// </param>
public sealed class ScreenJobs(
    IScreen screen,
    ILogger logger,
    TimeProvider? clock = null,
    AllowedApps? always = null,
    Func<ScreenAppQuestion, CancellationToken, Task<ScreenAppAnswer>>? ask = null,
    ScreenLimits? limits = null,
    TimeSpan? answerWait = null) : IDisposable
{
    #region Private Fields

    private readonly Lock gate = new();

    /// <summary>One screen job runs at a time: there is one pointer and one keyboard.</summary>
    private readonly SemaphoreSlim turn = new(1, 1);

    private readonly TimeProvider time = clock ?? TimeProvider.System;

    /// <summary>The windows of the session's last list, by id.</summary>
    private readonly Dictionary<string, ScreenWindow> listed = [];

    private readonly ScreenLimits refused = limits ?? ScreenLimits.For(LocalProcess.Platform);

    private readonly AllowedApps alwaysAllowed = always ?? new AllowedApps(null, logger);

    /// <summary>
    /// What the person answered for an app in a conversation, kept while this process runs. Null while the prompt is
    /// still open.
    /// </summary>
    private readonly Dictionary<Asked, ScreenAppAnswer?> asked = [];

    /// <summary>Completed when the prompt about an app in a conversation closes, answered or not.</summary>
    private readonly Dictionary<Asked, TaskCompletionSource> answering = [];

    private readonly TimeSpan waitForAnswer = answerWait ?? AnswerWait;

    /// <summary>
    /// The end of what was typed into each listed window in this session, so a refused text cannot be typed in two
    /// harmless halves. Kept in memory only, and gone with the session.
    /// </summary>
    private readonly Dictionary<string, string> typed = [];

    /// <summary>Ends a prompt that is still open when this is disposed.</summary>
    private readonly CancellationTokenSource closing = new();

    private ITimer? idle;

    /// <summary>The app of the window the session last acted in.</summary>
    private string? inUse;

    /// <summary>The name of the bot the session's person talks to, as its jobs carry it, made safe to show.</summary>
    private string holderBot = UnnamedBot;

    /// <summary>The size of the last picture of each listed window, which a point is checked against.</summary>
    private readonly Dictionary<string, ScreenSize> pictures = [];

    private Holder? holder;

    private DateTimeOffset lastJobAt;

    private int running;

    private bool disposed;

    private bool paused;

    /// <summary>True from a pause until one action of the holding run has been told the person took the screen back.</summary>
    private bool takenBackUnsaid;

    /// <summary>The window a foreground action of the bot brought forward, whose focus is therefore not the person's.</summary>
    private string? broughtForward;

    private CancellationTokenSource? acting;

    #endregion

    #region Constants

    public const string NoScreenSentence =
        "This computer does not offer its screen. Its person can turn on \"Let bots use this screen\" in the desktop app there.";

    public const string RoutineSentence =
        "A routine cannot use this computer's screen, because nobody may be at the computer.";

    public const string TakenBackSentence = "The person took the screen back. Ask them before you try again.";

    public const string IncompleteSentence = "The job came without what it needs.";

    public const string NotListedSentence =
        "That window is not in the last list of windows. List the windows again, then use an id from the list.";

    public const string NoPictureYetSentence =
        "Look at that window first: x and y are in the pixels of its last picture.";

    public const string UnknownKeySentence =
        "One of those keys is not a key this computer presses. Use the names the key tool lists, in lower case.";

    public const string BadPictureSentence = "The screen gave no picture that can be sent. Try again.";

    public const string FailedSentence = "The screen could not do that.";

    public const string QueueTimeSentence = "The steps took too long together, so the rest were not done.";

    public const string LockedQueueSentence = "The computer was locked, so the rest of the steps were not done.";

    /// <summary>What a bot is called when a screen job carries no name for it, as from an older server.</summary>
    public const string UnnamedBot = "A bot";

    /// <summary>The most characters of a bot's or an app's name this computer shows. A longer one is cut and ends "...".</summary>
    public const int MaxNameCharacters = 80;

    public const string RefusedKeysSentence =
        "That key combination is refused on this computer: it locks the screen, ends the session, opens a place to run commands, or deletes for good.";

    public const string RefusedTextSentence =
        "That text is refused on this computer: it has the shape of a command that destroys data or runs a download. If the person wants it, they type it themselves.";

    public const string SecureFieldSentence =
        "That is a password field, and a bot never types into one. Ask the person to type it on their own screen, then continue.";

    public const string UnknownFieldSentence =
        "This computer cannot tell whether that is a password field, so nothing is typed there. Look at the window again and name an element from its tree, or ask the person to type it.";

    public const string UnidentifiedAppSentence =
        "This computer could not tell which app that window belongs to, so no bot is let into it.";

    public const string TreeCutLine = "(The rest of the tree was left out.)";

    public const string DirectionSentence = "The direction is up, down, left or right.";

    public const string QueueMixSentence =
        "A queue acts by points in a picture or by the window's tree, not both. Send them as two queues.";

    public const string TouchSentence =
        $"A touch is 1 to 5 fingers, each through 1 to 16 places, and lasts at most 30 seconds. Only a touch of one finger holds still first.";

    public const string OpenWhatSentence = "Give app, the name of an app as the computer shows it, or link, a web link. Not both.";

    public const string WebLinkSentence = "The link is a web link that starts with https:// or http://.";

    /// <summary>
    /// Why a phone gives a bot no clipboard text. Android 10 and later let only the app in front, or the keyboard the
    /// person chose, read the clipboard, and this app is neither while a bot works.
    /// </summary>
    public const string PhoneClipboardSentence =
        "Android lets only the app in front, or the keyboard, read the clipboard, so this phone cannot give a bot what it holds. Ask the person to paste it into the conversation.";

    public const string EmptyClipboardSentence = "The clipboard holds no text.";

    /// <summary>What a clipboard written is answered with.</summary>
    public const string ClipboardWrittenSentence = "The text is on the clipboard.";

    /// <summary>The most characters remembered of what was typed into one window.</summary>
    public const int TypedTailCharacters = 256;

    /// <summary>The most characters of a window's tree that are sent, so a result stays within what the server takes.</summary>
    public const int MaxTreeCharacters = 200_000;

    /// <summary>The longest a queue lets the screen settle before it reads it for the result, in milliseconds.</summary>
    public const int MaxSettleMs = 2000;

    /// <summary>How often a queue step that watches reads the window's tree again.</summary>
    public static readonly TimeSpan WatchEvery = TimeSpan.FromMilliseconds(80);

    public static readonly TimeSpan MaxQueueTime = TimeSpan.FromMilliseconds(ConnectorLimits.MaxQueueMs);

    /// <summary>How long after its last screen job a session ends.</summary>
    public static readonly TimeSpan SessionIdle = TimeSpan.FromSeconds(120);

    /// <summary>
    /// How long an action waits for the person to answer the prompt it opened, so a yes lets the bot carry on
    /// without being asked to try again.
    /// </summary>
    public static readonly TimeSpan AnswerWait = TimeSpan.FromSeconds(60);

    /// <summary>What a question about the whole screen is kept under, in place of an app's identity.</summary>
    public const string WholeScreenId = "*";

    /// <summary>The longest letting go of held keys and buttons may take.</summary>
    public static readonly TimeSpan ReleaseLimit = TimeSpan.FromSeconds(10);

    #endregion

    #region Properties

    /// <summary>
    /// "Let bots take over the screen": when on, an action the system cannot do in the background brings its window
    /// forward and acts there. Off unless the person turns it on.
    /// </summary>
    public bool TakeOver { get; set; }

    /// <summary>
    /// What the person chose on this computer about the per-app question and the device's own refusals. It is set by
    /// the program that hosts the screen, from its own switches, and by nothing else: the desktop app from its card,
    /// the Android companion from its screen. No job, no server answer and no bot's words change it. Until the person
    /// changes one, every limit holds.
    /// </summary>
    public ScreenChoices Choices { get; set; } = ScreenChoices.Safe;

    /// <summary>True from <see cref="Pause"/>, or from the person focusing the bot's window, until <see cref="Resume"/>.</summary>
    public bool Paused
    {
        get
        {
            lock (gate)
            {
                return paused;
            }
        }
    }

    /// <summary>What the desktop app shows of the screen now. <see cref="Changed"/> says when to read it again.</summary>
    public ScreenStatus Status
    {
        get
        {
            lock (gate)
            {
                var ended = running == 0 && time.GetUtcNow() - lastJobAt >= SessionIdle;
                var held = holder is not null && !ended;
                return new ScreenStatus(held, paused, held ? inUse : null, held ? holderBot : null);
            }
        }
    }

    /// <summary>
    /// Raised when <see cref="Status"/> changed: a session started or ended, the screen was paused or resumed, or the
    /// bot moved to another app. Raised too when the person's "Always allow" was kept, which changes the list the
    /// desktop app shows. Raised on whichever thread the change happened on.
    /// </summary>
    public event Action? Changed;

    #endregion

    #region Public Methods

    public static bool IsScreenJob(string kind) =>
        kind is ConnectorJobKinds.ScreenWindows or ConnectorJobKinds.ScreenLook or ConnectorJobKinds.ScreenTree
            or ConnectorJobKinds.ScreenClick or ConnectorJobKinds.ScreenRepeat or ConnectorJobKinds.ScreenQueue
            or ConnectorJobKinds.ScreenType or ConnectorJobKinds.ScreenKey or ConnectorJobKinds.ScreenScroll
            or ConnectorJobKinds.ScreenOpen or ConnectorJobKinds.ScreenClipboardRead or ConnectorJobKinds.ScreenClipboardWrite
            or ConnectorJobKinds.ScreenNotifications;

    /// <summary>
    /// What a job from another conversation is told while one holds the screen: which bot holds it, when it is free
    /// again by itself, and how its person frees it at once.
    /// </summary>
    public static string InUseSentence(string computer, string bot) =>
        $"{computer}'s screen is in use by {bot} in another conversation. It is free again {SessionIdle.TotalSeconds:0} seconds after that conversation's last action, or at once when its person presses Pause and then Resume on {computer}.";

    public static string PausedSentence(string person, string computer) => $"{person} paused the screen of {computer}.";

    public static string LockedSentence(string computer) => $"{computer} is locked.";

    /// <summary>
    /// A bot's name as this computer shows it to its person. The server sends it, so it is text to show and nothing
    /// else, and a missing or empty one is <see cref="UnnamedBot"/>. It is never compared, parsed or acted on.
    /// </summary>
    public static string BotName(string? sent) => Shown(sent, UnnamedBot);

    /// <summary>
    /// A name from somewhere else, a bot's from the server or an app's from the app itself, as text a person can be
    /// shown: control and format characters go, white space becomes single spaces, and a long name is cut. With
    /// nothing left it is <paramref name="unnamed"/>.
    /// </summary>
    public static string Shown(string? sent, string unnamed)
    {
        if (string.IsNullOrWhiteSpace(sent))
        {
            return unnamed;
        }

        var shown = new StringBuilder(Math.Min(sent.Length, MaxNameCharacters));
        var gap = false;

        foreach (var rune in sent.EnumerateRunes())
        {
            if (Rune.IsWhiteSpace(rune))
            {
                gap = shown.Length > 0;
                continue;
            }

            if (Rune.GetUnicodeCategory(rune) is UnicodeCategory.Control or UnicodeCategory.Format or UnicodeCategory.Surrogate
                or UnicodeCategory.PrivateUse or UnicodeCategory.OtherNotAssigned or UnicodeCategory.LineSeparator
                or UnicodeCategory.ParagraphSeparator)
            {
                continue;
            }

            if (shown.Length + (gap ? 1 : 0) + rune.Utf16SequenceLength > MaxNameCharacters)
            {
                return $"{shown}...";
            }

            if (gap)
            {
                shown.Append(' ');
                gap = false;
            }

            shown.Append(rune);
        }

        return shown.Length == 0 ? unnamed : shown.ToString();
    }

    public static string BackgroundSentence(string app) => $"{app} cannot be used in the background.";

    /// <summary>What an opened app is answered with: it is on the screen, and its windows are not listed yet.</summary>
    public static string OpenedSentence(string app) => $"{app} is open. List the windows again to use it.";

    /// <summary>What the first action in an app in a conversation is answered, while the app shows its prompt.</summary>
    public static string NeedsYesSentence(string bot, string app) => $"{bot} needs your yes to use {app}.";

    public static string NotAllowedSentence(string person, string app) => $"{person} did not allow {app} in this conversation.";

    public static string CannotAskSentence(string app) =>
        $"{app} needs its person's yes, and this computer has no way to ask for it yet.";

    public static string RefusedAppSentence(string app) =>
        $"Bots are never let into {app} on this computer. Ask the person to do that part themselves.";

    public static string WholeScreenSentence(string app) =>
        $"The whole screen is not pictured while {app} is open, because what it shows is never sent to a bot. Look at one window instead.";

    /// <summary>The screen as a connector reports it in its state: the primary display and this computer's system.</summary>
    public async Task<ConnectorScreenItem> Offered(CancellationToken cancellationToken)
    {
        var size = await screen.Size(cancellationToken);
        return new ConnectorScreenItem(size.Width, size.Height, refused.Platform);
    }

    /// <summary>
    /// The person stops the bot: Esc, or Pause in the app. The action that is running is stopped and what it held is
    /// let go, and every screen job is answered at once until <see cref="Resume"/>.
    /// </summary>
    public void Pause()
    {
        lock (gate)
        {
            if (paused)
            {
                return;
            }

            paused = true;
            takenBackUnsaid = true;
            acting?.Cancel();
        }

        Announce();
    }

    /// <summary>
    /// Only the person resumes, from the app. Pause and then Resume also frees the screen from the conversation that
    /// held it, when none of its jobs is running, so the next conversation to ask gets it at once.
    /// </summary>
    public void Resume()
    {
        lock (gate)
        {
            paused = false;
            takenBackUnsaid = false;

            if (holder is not null && running == 0)
            {
                EndSession();
            }
        }

        Announce();
    }

    /// <summary>
    /// Does one screen job for <paramref name="caller"/>. A paused screen and a session another run holds are
    /// answered at once. An action the computer refuses answers <c>done</c> false with a sentence; a refused look or
    /// list, and anything that fails, is an error result.
    /// </summary>
    public async Task<LocalJobOutcome> Do(string kind, JsonElement request, ScreenCaller caller, CancellationToken cancellationToken)
    {
        var action = kind is not (ConnectorJobKinds.ScreenWindows or ConnectorJobKinds.ScreenLook or ConnectorJobKinds.ScreenClipboardRead
            or ConnectorJobKinds.ScreenNotifications or ConnectorJobKinds.ScreenTree);

        if (Read<LocalScreenJob>(request) is not { } job || !IsRootId(job.Run) || !IsRootId(job.Conversation))
        {
            return Refused(action, IncompleteSentence);
        }

        var asking = new Holder(caller.Connector, job.Conversation.ToLowerInvariant());
        var bot = BotName(job.Bot);

        if (Enter(asking, bot, caller, action) is { } busy)
        {
            return Refused(action, busy.Sentence, busy.Code);
        }

        try
        {
            using var lifetime = JobLifetime(cancellationToken);

            if (lifetime is null)
            {
                return Error(NoScreenSentence);
            }

            await turn.WaitAsync(lifetime.Token);

            try
            {
                lifetime.Token.ThrowIfCancellationRequested();
                var result = await Run(kind, request, asking, bot, caller, action, lifetime.Token);
                return closing.IsCancellationRequested ? Error(NoScreenSentence) : result;
            }
            finally
            {
                turn.Release();
            }
        }
        catch (OperationCanceledException stopped) when (
            closing.IsCancellationRequested && !cancellationToken.IsCancellationRequested)
        {
            logger.LogDebug("Screen closed during a job ({Reason}).", stopped.GetType().Name);
            return Error(NoScreenSentence);
        }
        finally
        {
            Leave();
        }
    }

    public void Dispose()
    {
        lock (gate)
        {
            if (disposed)
            {
                return;
            }

            disposed = true;
            idle?.Dispose();

            // Every admitted job still owns a wait or a release. The last one disposes the semaphore.
            if (running == 0)
            {
                turn.Dispose();
            }
        }

        closing.Cancel();
        closing.Dispose();
    }

    #endregion

    #region Session And Pause

    /// <summary>
    /// Lets the job into the session, or says at once why not. A session starts at the first job of a conversation and
    /// ends <see cref="SessionIdle"/> after its last; until then no other conversation or connector gets in. Every run
    /// of the holding conversation is let in: each message the person sends starts a new run there.
    /// </summary>
    private Refusal? Enter(Holder asking, string bot, ScreenCaller caller, bool action)
    {
        bool started;

        lock (gate)
        {
            if (disposed)
            {
                return new(NoScreenSentence);
            }

            if (WhilePaused(asking, caller, action) is { } stopped)
            {
                return new(stopped, ConnectorRefusalCodes.Paused);
            }

            var now = time.GetUtcNow();

            if (holder is not null && running == 0 && now - lastJobAt >= SessionIdle)
            {
                EndSession();
            }

            started = holder is null;
            holder ??= asking;

            if (holder != asking)
            {
                return new(InUseSentence(caller.Computer, holderBot));
            }

            running++;
            lastJobAt = now;
            holderBot = bot;
        }

        if (started)
        {
            Announce();
        }

        return null;
    }

    private CancellationTokenSource? JobLifetime(CancellationToken cancellationToken)
    {
        lock (gate)
        {
            return disposed ? null : CancellationTokenSource.CreateLinkedTokenSource(closing.Token, cancellationToken);
        }
    }

    private void Leave()
    {
        lock (gate)
        {
            running--;
            lastJobAt = time.GetUtcNow();

            if (running == 0 && disposed)
            {
                turn.Dispose();
                return;
            }

            if (running == 0)
            {
                // The host is told when the session ends, which nothing else would wake this for.
                idle ??= time.CreateTimer(_ => EndWhenIdle(), null, Timeout.InfiniteTimeSpan, Timeout.InfiniteTimeSpan);
                idle.Change(SessionIdle, Timeout.InfiniteTimeSpan);
            }
        }
    }

    private void EndWhenIdle()
    {
        lock (gate)
        {
            if (disposed || holder is null || running > 0 || time.GetUtcNow() - lastJobAt < SessionIdle)
            {
                return;
            }

            EndSession();
        }

        Announce();
    }

    private void EndSession()
    {
        holder = null;
        listed.Clear();
        pictures.Clear();
        typed.Clear();
        broughtForward = null;
        inUse = null;
        holderBot = UnnamedBot;
    }

    private void Announce()
    {
        try
        {
            Changed?.Invoke();
        }
        catch (Exception exception)
        {
            // What the host does with the news must not end a screen job.
            logger.LogWarning("Telling the app the screen changed failed: {Failure}", exception.GetType().Name);
        }
    }

    /// <summary>
    /// What a job is told while the screen is paused, or null when it is not. The holding run's first action after
    /// the pause is told the person took the screen back; every other job is told who paused it.
    /// </summary>
    private string? WhilePaused(Holder asking, ScreenCaller caller, bool action)
    {
        lock (gate)
        {
            if (!paused)
            {
                return null;
            }

            if (!action || !takenBackUnsaid || holder != asking)
            {
                return PausedSentence(caller.Person, caller.Computer);
            }

            takenBackUnsaid = false;
            return TakenBackSentence;
        }
    }

    /// <summary>True, once said, when the person stopped the action that is running.</summary>
    private bool StoppedByThePerson()
    {
        lock (gate)
        {
            if (!paused)
            {
                return false;
            }

            takenBackUnsaid = false;
            return true;
        }
    }

    /// <summary>
    /// True when the person took the screen back: they paused it, or the window the bot is about to act in has focus
    /// and the bot did not bring it forward itself, which pauses it. Focus in any other window changes nothing.
    /// </summary>
    private async Task<bool> TakenBack(string window, CancellationToken cancellationToken)
    {
        if (StoppedByThePerson())
        {
            return true;
        }

        var focused = await screen.Focused(cancellationToken);
        bool took;

        lock (gate)
        {
            if (!string.Equals(focused, broughtForward, StringComparison.Ordinal))
            {
                broughtForward = null;
            }

            // Focus on the bot's window is the person's unless the bot's own foreground action put it there.
            took = !paused && string.Equals(focused, window, StringComparison.Ordinal) && broughtForward is null;
            paused = paused || took;
            takenBackUnsaid = takenBackUnsaid && !paused;
        }

        if (took)
        {
            Announce();
        }

        return Paused;
    }

    #endregion

    #region Jobs

    private async Task<LocalJobOutcome> Run(
        string kind,
        JsonElement request,
        Holder asking,
        string bot,
        ScreenCaller caller,
        bool action,
        CancellationToken cancellationToken)
    {
        var queued = kind is ConnectorJobKinds.ScreenQueue;
        LocalJobOutcome Answer(string sentence, string? code = null) => queued ? Unqueued(sentence, code) : Refused(action, sentence, code);

        try
        {
            // The person may have paused the screen while this job waited its turn.
            if (WhilePaused(asking, caller, action) is { } stopped)
            {
                return Answer(stopped, ConnectorRefusalCodes.Paused);
            }

            var job = kind switch
            {
                ConnectorJobKinds.ScreenWindows => new Checked(null, Windows),
                ConnectorJobKinds.ScreenLook => Look(Read<LocalScreenLookJob>(request)),
                ConnectorJobKinds.ScreenTree => Tree(Read<LocalScreenLookJob>(request)),
                ConnectorJobKinds.ScreenClick => Click(Read<LocalScreenClickJob>(request)),
                ConnectorJobKinds.ScreenType => Type(Read<LocalScreenTypeJob>(request)),
                ConnectorJobKinds.ScreenKey => Key(Read<LocalScreenKeyJob>(request), false),
                ConnectorJobKinds.ScreenRepeat => Key(Read<LocalScreenKeyJob>(request), true),
                ConnectorJobKinds.ScreenScroll => Scroll(Read<LocalScreenScrollJob>(request)),
                ConnectorJobKinds.ScreenQueue => Queue(Read<LocalScreenQueueJob>(request)),
                ConnectorJobKinds.ScreenOpen => Open(Read<LocalScreenOpenJob>(request), asking, bot, caller),
                ConnectorJobKinds.ScreenNotifications => new Checked(null, Notifications),
                ConnectorJobKinds.ScreenClipboardRead => ClipboardRead(),
                ConnectorJobKinds.ScreenClipboardWrite => ClipboardWrite(Read<LocalScreenClipboardWriteJob>(request)),
                _ => new Checked($"This connector does not do {kind} jobs. Update the connector on this computer.", null),
            };

            // Everything above read the job only. The screen is first touched below, by a job that passed.
            if (job.Refusal is not null || job.Work is null)
            {
                return Answer(job.Refusal ?? IncompleteSentence);
            }

            if (await screen.Locked(cancellationToken))
            {
                return Answer(LockedSentence(caller.Computer), ConnectorRefusalCodes.NeedsPerson);
            }

            if (job.App is { } app && await Unanswered(asking, bot, caller, app, cancellationToken) is { } unanswered)
            {
                return Answer(unanswered.Sentence, unanswered.Code);
            }

            cancellationToken.ThrowIfCancellationRequested();
            return await job.Work(cancellationToken);
        }
        catch (ConnectorRefusedException refusal)
        {
            return Answer(refusal.Message);
        }
        catch (Exception exception) when (exception is not OperationCanceledException || !cancellationToken.IsCancellationRequested)
        {
            // The message may quote what was typed or what the screen showed, so only the kind of failure is kept.
            logger.LogWarning("A screen job failed: {Failure}", exception.GetType().Name);
            return queued ? Unqueued(FailedSentence) : Error(FailedSentence);
        }
    }

    private async Task<LocalJobOutcome> Windows(CancellationToken cancellationToken)
    {
        var windows = await screen.Windows(cancellationToken);

        lock (gate)
        {
            listed.Clear();

            foreach (var window in windows.Where(window => window is not null && IsId(window.Id)))
            {
                listed[window.Id] = window;
            }

            foreach (var gone in pictures.Keys.Concat(typed.Keys).Where(id => !listed.ContainsKey(id)).ToList())
            {
                pictures.Remove(gone);
                typed.Remove(gone);
            }

            var windowsToShow = listed.Values.Select(DescribeWindow);
            return Ok(new LocalScreenWindowsResult([.. windowsToShow.OrderBy(window => window.Usable is false)]));
        }
    }

    private LocalScreenWindow DescribeWindow(ScreenWindow window)
    {
        var usable = Limit(window) is ScreenAppLimit.None;
        return new LocalScreenWindow(
            window.Id,
            window.App,
            usable ? window.Title : null,
            refused.Platform == "android" ? usable : null,
            IsHome: refused.Platform == "android" && usable && window.IsHome);
    }

    /// <summary>
    /// The notifications showing, as text. A read like the list of windows: the person's yes for the screen was the
    /// server's to ask, and a notification of an app no bot is let into (or that the system does not name) is left out
    /// before anything is sent, whatever the person chose to allow.
    /// </summary>
    private async Task<LocalJobOutcome> Notifications(CancellationToken cancellationToken)
    {
        var showing = await screen.Notifications(cancellationToken);
        return Ok(ScreenNotifications.Shape(showing, KeptOutOf));
    }

    /// <summary>True for a notification of an app no bot is let into, or of one the system does not name.</summary>
    private bool KeptOutOf(ScreenNotification notification) =>
        Limit(new ScreenWindow(string.Empty, notification.App, null, notification.AppId)) is not ScreenAppLimit.None;

    private Checked Tree(LocalScreenLookJob? job)
    {
        if (job is not { TreeOnly: true, Window: { } window }
            || job.Find is { } find && (string.IsNullOrWhiteSpace(find)
                || find.Length > ConnectorLimits.MaxTreeSearchCharacters || find.Any(char.IsControl)))
        {
            return new(IncompleteSentence, null);
        }

        return WindowRefusal(window) is { } refusal
            ? new(refusal, null)
            : new(null, stopping => ReadTree(window, job.Find, stopping));
    }

    private async Task<LocalJobOutcome> ReadTree(string window, string? find, CancellationToken cancellationToken)
    {
        // A fresh snapshot can change the window's geometry even if the driver fails partway through.
        lock (gate)
        {
            pictures.Remove(window);
        }

        var tree = await screen.ReadTree(window, cancellationToken);

        if (string.IsNullOrWhiteSpace(tree))
        {
            return Error(
                "No accessibility tree was available. Use local_look with a picture.",
                ConnectorRefusalCodes.NoTree);
        }

        var truncated = tree.Length > MaxTreeCharacters || tree.Contains(TreeCutLine, StringComparison.Ordinal);
        var text = Cut(tree)!;

        if (find is not null)
        {
            text = MatchingLines(text, find);
        }

        return Ok(new LocalScreenTreeResult(text, truncated));
    }

    private static string MatchingLines(string text, string find)
    {
        var matches = new StringBuilder();

        foreach (var line in text.AsSpan().EnumerateLines())
        {
            if (!line.Contains(find, StringComparison.OrdinalIgnoreCase) || line.SequenceEqual(TreeCutLine))
            {
                continue;
            }

            if (matches.Length > 0)
            {
                matches.Append('\n');
            }

            matches.Append(line);
        }

        return matches.ToString();
    }

    private Checked Look(LocalScreenLookJob? job)
    {
        if (job is not { TreeOnly: false, Find: null })
        {
            return new(IncompleteSentence, null);
        }

        var ask = PictureAsk(job);
        return job.Window is not null && WindowRefusal(job.Window) is { } refusal
            ? new(refusal, null)
            : new(null, stopping => Look(job.Window, ask, stopping));
    }

    /// <summary>
    /// The picture a look asks for, bounded here whatever the server sent: a side outside the limits is taken as the
    /// nearest limit, and a quality outside 1 to 100 asks for a PNG.
    /// </summary>
    private static ScreenPictureAsk PictureAsk(LocalScreenLookJob job) =>
        new(
            Math.Clamp(
                job.Side ?? ConnectorLimits.MaxPictureSide,
                ConnectorLimits.MinPictureSide,
                ConnectorLimits.MaxPictureSide),
            job.Quality is >= 1 and <= 100 ? job.Quality : null);

    /// <summary>
    /// The app whose window keeps the whole screen from being pictured: one that shows secrets or money, wherever on
    /// the screen it is. Read from the windows open now, not from the last list.
    /// </summary>
    private async Task<string?> KeptOutOfThePicture(CancellationToken cancellationToken) =>
        (await screen.Windows(cancellationToken))
            .FirstOrDefault(window => window is not null && Limit(window) is ScreenAppLimit.Secrets or ScreenAppLimit.Money)
            is { } kept
                ? WholeScreenSentence(NameOf(kept))
                : null;

    /// <summary>
    /// The picture, with the window's tree as text. The picture goes out beside the result and is kept nowhere; only
    /// the size it came at is remembered, to check a later point against, so a point lands by the picture the server
    /// saw.
    /// </summary>
    private async Task<LocalJobOutcome> Look(string? window, ScreenPictureAsk ask, CancellationToken cancellationToken)
    {
        if (window is null && await KeptOutOfThePicture(cancellationToken) is { } kept)
        {
            return Error(kept);
        }

        var capture = await screen.Capture(window, ask, cancellationToken);

        if (!CanBeSent(capture, ask))
        {
            return Error(BadPictureSentence);
        }

        if (window is null)
        {
            return new LocalJobOutcome(Json(new LocalScreenLookResult(capture.Width, capture.Height)), false, capture.Picture);
        }

        lock (gate)
        {
            pictures[window] = new ScreenSize(capture.Width, capture.Height);
        }

        return new LocalJobOutcome(Json(new LocalScreenLookResult(capture.Width, capture.Height, Cut(capture.Tree))), false, capture.Picture);
    }

    private Checked Click(LocalScreenClickJob? job)
    {
        if (job is null)
        {
            return new(IncompleteSentence, null);
        }

        if ((WindowRefusal(job.Window) ?? TargetRefusal(job.Window, job.Element, job.X, job.Y, required: true)) is { } refusal)
        {
            return new(refusal, null);
        }

        ScreenButton? button = job.Button switch
        {
            "left" => ScreenButton.Left,
            "right" => ScreenButton.Right,
            "middle" => ScreenButton.Middle,
            _ => null,
        };

        if (button is not { } pressed)
        {
            return new("The button is left, right or middle.", null);
        }

        var target = new ScreenTarget(job.Element, job.X, job.Y);
        return new(
            null,
            cancellationToken => Act(
                job.Window,
                [(foreground, stopping) => screen.Click(job.Window, target, pressed, job.Twice, foreground, stopping)],
                cancellationToken),
            Listed(job.Window));
    }

    /// <summary>
    /// Types the text a piece at a time, so the person can stop it between two pieces, and never as one call the
    /// screen cannot be stopped in.
    /// </summary>
    private Checked Type(LocalScreenTypeJob? job)
    {
        if (job is null)
        {
            return new(IncompleteSentence, null);
        }

        if ((WindowRefusal(job.Window) ?? ElementRefusal(job.Element) ?? TextRefusal(job.Text) ?? ShapeRefusal(job.Window, job.Text)) is { } refusal)
        {
            return new(refusal, null);
        }

        return new(
            null,
            cancellationToken => Act(
                job.Window,
                Chunks(job.Text).Select<string, Func<bool, CancellationToken, Task<ScreenAct>>>(
                    chunk => (foreground, stopping) => TypeAndRemember(job.Window, job.Element, chunk, foreground, stopping)),
                cancellationToken,
                stopping => FieldRefusal(job.Window, job.Element, stopping)),
            Listed(job.Window));
    }

    private async Task<ScreenAct> TypeAndRemember(string window, string? element, string text, bool foreground, CancellationToken cancellationToken)
    {
        var came = await screen.Type(window, element, text, foreground, cancellationToken);

        if (came is ScreenAct.Done)
        {
            Remember(window, text);
        }

        return came;
    }

    private async Task<ScreenAct> PressAndRemember(string window, List<string> keys, bool foreground, CancellationToken cancellationToken)
    {
        var came = await screen.Key(window, keys, foreground, cancellationToken);

        if (came is ScreenAct.Done && ScreenLimits.Typed(keys) is { } character)
        {
            Remember(window, character.ToString());
        }

        return came;
    }

    /// <summary>
    /// Why nothing is typed where the text or the key would land: the field is a password field, or the system cannot
    /// say that it is not one. Asked of the screen each time, since focus moves and a tree grows old.
    /// </summary>
    private async Task<string?> FieldRefusal(string window, string? element, CancellationToken cancellationToken) =>
        await screen.Field(window, element, cancellationToken) switch
        {
            ScreenField.Open => null,
            ScreenField.Secure => SecureFieldSentence,
            _ => UnknownFieldSentence,
        };

    private Checked Key(LocalScreenKeyJob? job, bool repeating)
    {
        if (job is null || repeating != job.Repeat.HasValue
            || repeating && (job.Repeat is < 2 or > ConnectorLimits.MaxNavigationPresses
                || !ScreenKeys.CanRepeat(job.Keys)))
        {
            return new(IncompleteSentence, null);
        }

        // Android Home is global. An empty id supports an empty window list. Check any supplied id as usual.
        var leaves = refused.Leaves(job.Keys);
        var windowRefusal = leaves && job.Window is "" ? null
            : leaves ? ListedRefusal(job.Window) : WindowRefusal(job.Window);

        if ((windowRefusal ?? KeysRefusal(job.Keys) ?? CombinationRefusal(job.Window, job.Keys)) is { } refusal)
        {
            return new(refusal, null);
        }

        List<string> keys = [.. job.Keys];
        var needsYes = leaves ? WholeScreen() : Listed(job.Window);
        Func<bool, CancellationToken, Task<ScreenAct>> press =
            (foreground, stopping) => PressAndRemember(job.Window, keys, foreground, stopping);
        return new(
            null,
            cancellationToken => Act(
                job.Window,
                Enumerable.Repeat(press, job.Repeat ?? 1),
                cancellationToken,
                repeating ? NavigationRefusal
                    : ScreenLimits.WouldType(keys) ? stopping => FieldRefusal(job.Window, null, stopping) : null),
            needsYes);
    }

    private async Task<string?> NavigationRefusal(CancellationToken cancellationToken) =>
        await screen.Locked(cancellationToken) ? "The screen locked. Look again before continuing." : null;

    private Checked Scroll(LocalScreenScrollJob? job)
    {
        if (job is null)
        {
            return new(IncompleteSentence, null);
        }

        if ((WindowRefusal(job.Window) ?? TargetRefusal(job.Window, job.Element, job.X, job.Y, required: false)) is { } refusal)
        {
            return new(refusal, null);
        }

        ScreenDirection? direction = job.Direction switch
        {
            "up" => ScreenDirection.Up,
            "down" => ScreenDirection.Down,
            "left" => ScreenDirection.Left,
            "right" => ScreenDirection.Right,
            _ => null,
        };

        if (direction is not { } way)
        {
            return new(DirectionSentence, null);
        }

        if (job.Amount is < 1 or > ConnectorLimits.MaxScrollClicks)
        {
            return new($"Scroll by 1 to {ConnectorLimits.MaxScrollClicks}.", null);
        }

        var target = new ScreenTarget(job.Element, job.X, job.Y);
        return new(
            null,
            cancellationToken => Act(
                job.Window,
                [(foreground, stopping) => screen.Scroll(job.Window, target, way, job.Amount, foreground, stopping)],
                cancellationToken),
            Listed(job.Window));
    }

    /// <summary>
    /// Opens an app by its name, or a web link in the app that opens it. Nothing is opened before the app that would
    /// open is known: it is checked as an action in it would be, refused apps and the person's yes alike, so a bot
    /// cannot open by name what it could not use by touch. A link is a web link and nothing else, so no link starts
    /// a call, a message or an app's own scheme.
    /// </summary>
    private Checked Open(LocalScreenOpenJob? job, Holder asking, string bot, ScreenCaller caller)
    {
        if (job is null)
        {
            return new(IncompleteSentence, null);
        }

        if (OpeningRefusal(job.App, job.Link, out var link) is { } refusal)
        {
            return new(refusal, null);
        }

        return new(
            null,
            async cancellationToken =>
            {
                if (StoppedByThePerson())
                {
                    return NotDone(TakenBackSentence, ConnectorRefusalCodes.Paused);
                }

                var app = await screen.Opener(job.App?.Trim(), link, cancellationToken);

                if (AppRefusal(app) is { } refused)
                {
                    return NotDone(refused);
                }

                if (await Unanswered(asking, bot, caller, app, cancellationToken) is { } unanswered)
                {
                    return NotDone(unanswered.Sentence, unanswered.Code);
                }

                if (StoppedByThePerson())
                {
                    return NotDone(TakenBackSentence, ConnectorRefusalCodes.Paused);
                }

                return await screen.Open(app, link, cancellationToken) is ScreenAct.Done
                    ? Ok(new LocalScreenActionResult(true, OpenedSentence(NameOf(app))))
                    : NotDone(BackgroundSentence(NameOf(app)));
            });
    }


    /// <summary>
    /// The clipboard's text. No phone gives it (<see cref="PhoneClipboardSentence"/>), and nothing is read here before
    /// that is said. Text that looks like a secret is never sent: the computer answers that it does, and the text goes
    /// no further than this call.
    /// </summary>
    private Checked ClipboardRead() =>
        string.Equals(refused.Platform, "android", StringComparison.Ordinal)
            ? new(PhoneClipboardSentence, null)
            : new(
                null,
                async cancellationToken =>
                {
                    var text = await screen.ReadClipboard(cancellationToken);

                    if (string.IsNullOrEmpty(text))
                    {
                        return Error(EmptyClipboardSentence);
                    }

                    if (ClipboardText.LooksSecret(text))
                    {
                        return Error(ClipboardText.SecretSentence);
                    }

                    var cut = text.Length > ConnectorLimits.MaxClipboardCharacters;
                    return Ok(new LocalScreenClipboardResult(cut ? CutAtCharacter(text, ConnectorLimits.MaxClipboardCharacters) : text, cut));
                },
                WholeScreen());

    /// <summary>
    /// Puts a text on the clipboard, replacing what it holds. The text is checked as typed text is: within the limit,
    /// without secrets and without the shapes of a command this computer never types, since a person may paste it
    /// where it would run.
    /// </summary>
    private Checked ClipboardWrite(LocalScreenClipboardWriteJob? job)
    {
        if (job is null)
        {
            return new(IncompleteSentence, null);
        }

        if (job.Text is not { Length: > 0 and <= ConnectorLimits.MaxClipboardCharacters })
        {
            return new($"The text for the clipboard is 1 to {ConnectorLimits.MaxClipboardCharacters} characters long.", null);
        }

        if (job.Text.Any(character => char.IsControl(character) && character is not '\n' and not '\r' and not '\t'))
        {
            return new("The text for the clipboard cannot hold control characters other than new lines and tabs.", null);
        }

        if (ClipboardText.LooksSecret(job.Text))
        {
            return new(ClipboardText.SecretSentence, null);
        }

        if (Choices.RefuseText && ScreenLimits.RefusesText(job.Text))
        {
            return new(RefusedTextSentence, null);
        }

        return new(
            null,
            async cancellationToken =>
            {
                if (StoppedByThePerson())
                {
                    return NotDone(TakenBackSentence, ConnectorRefusalCodes.Paused);
                }

                await screen.WriteClipboard(job.Text, cancellationToken);
                return Ok(new LocalScreenActionResult(true, ClipboardWrittenSentence));
            },
            WholeScreen());
    }

    /// <summary>
    /// What a job that touches no window is asked for where the person chose to be asked once for the whole screen:
    /// the screen itself, which <see cref="Unanswered"/> asks about by the computer's name. Otherwise nothing, since no
    /// app is involved.
    /// </summary>
    private ScreenWindow? WholeScreen() => AsksForTheScreen ? new ScreenWindow(WholeScreenId, string.Empty, null, null) : null;

    /// <summary>The text cut to at most <paramref name="length"/> characters, never between the halves of a surrogate pair.</summary>
    private static string CutAtCharacter(string text, int length) =>
        char.IsHighSurrogate(text[length - 1]) ? text[..(length - 1)] : text[..length];

    #endregion

    #region A Queue

    /// <summary>
    /// Several actions in one job, so nothing waits on the server between them. Each is checked and done exactly as
    /// its own job would be: the same refusals, the same pause, the same yes for the app. What the server chose is the
    /// order and what to watch for; where a step names its element by text, this computer finds it when the step
    /// fires.
    /// </summary>
    private Checked Queue(LocalScreenQueueJob? job)
    {
        if (job?.Steps is not { Count: > 0 and <= ConnectorLimits.MaxQueueSteps } steps
            || steps.Any(step => step is null || !WellFormed(step)))
        {
            return new(IncompleteSentence, null);
        }

        if (WindowRefusal(job.Window) is { } refusal)
        {
            return new(refusal, null);
        }

        // A tree read drops the geometry a point is checked against, so the two cannot share a queue.
        return steps.Any(UsesAPoint) && steps.Any(Watches)
            ? new(QueueMixSentence, null)
            : new(null, stopping => RunQueue(job, stopping), Listed(job.Window));
    }

    private async Task<LocalJobOutcome> RunQueue(LocalScreenQueueJob job, CancellationToken cancellationToken)
    {
        var started = time.GetTimestamp();
        var ran = 0;

        foreach (var step in job.Steps)
        {
            cancellationToken.ThrowIfCancellationRequested();

            if (time.GetElapsedTime(started) >= MaxQueueTime)
            {
                return await Ended(job, ran, new(ScreenQueueStops.Timeout, QueueTimeSentence), cancellationToken);
            }

            if (ran > 0 && await Locked(cancellationToken))
            {
                return await Ended(job, ran, new(ScreenQueueStops.Refused, LockedQueueSentence, ConnectorRefusalCodes.NeedsPerson), cancellationToken);
            }

            if (await Step(job, step, ran + 1, started, cancellationToken) is { } ended)
            {
                return await Ended(job, ran, ended, cancellationToken);
            }

            ran++;
        }

        return await Ended(job, ran, new(ScreenQueueStops.Done, null), cancellationToken);
    }

    /// <summary>Carries out one step. Null when it was done. Otherwise why the queue ends at it.</summary>
    private async Task<QueueEnd?> Step(LocalScreenQueueJob job, LocalScreenQueueStep step, int number, long started, CancellationToken cancellationToken)
    {
        try
        {
            var found = new Dictionary<string, string>(StringComparer.Ordinal);

            if (Watches(step) && await Watch(job.Window, step, number, started, found, cancellationToken) is { } watched)
            {
                return watched;
            }

            var inner = Inner(job, step, found);

            return inner.Refusal is not null || inner.Work is null
                ? new(ScreenQueueStops.Refused, inner.Refusal ?? IncompleteSentence)
                : Failure(await inner.Work(cancellationToken));
        }
        catch (ConnectorRefusedException refusal)
        {
            // The steps before this one stay done, so the refusal ends the queue here and does not replace its result.
            return new(ScreenQueueStops.Refused, refusal.Message);
        }
        catch (Exception exception) when (exception is not OperationCanceledException || !cancellationToken.IsCancellationRequested)
        {
            // A failure here must not hide the steps already done: the server would do them again. The message may
            // quote what was typed or shown, so only the kind of failure is kept.
            logger.LogWarning("A step of a screen queue failed: {Failure}", exception.GetType().Name);
            return new(ScreenQueueStops.Refused, FailedSentence);
        }
    }

    /// <summary>The lock is read again between steps, as it is before every single job. A screen that cannot say is not locked.</summary>
    private async Task<bool> Locked(CancellationToken cancellationToken)
    {
        try
        {
            return await screen.Locked(cancellationToken);
        }
        catch (Exception exception) when (exception is not OperationCanceledException || !cancellationToken.IsCancellationRequested)
        {
            logger.LogWarning("The lock could not be read between steps: {Failure}", exception.GetType().Name);
            return false;
        }
    }

    /// <summary>
    /// Reads the window's tree until it shows what the step watches for and every element the step names by text is
    /// found, once. Null then, with the elements in <paramref name="found"/>. Otherwise why the queue ends here.
    /// </summary>
    private async Task<QueueEnd?> Watch(
        string window,
        LocalScreenQueueStep step,
        int number,
        long started,
        Dictionary<string, string> found,
        CancellationToken cancellationToken)
    {
        var wait = TimeSpan.FromMilliseconds(Math.Clamp(step.WaitMs ?? 0, 0, ConnectorLimits.MaxQueueWaitMs));
        var began = time.GetTimestamp();
        List<string> names = [.. NamedByText(step)];

        while (true)
        {
            if (await TakenBack(window, cancellationToken))
            {
                return new(ScreenQueueStops.Refused, TakenBackSentence, ConnectorRefusalCodes.Paused);
            }

            lock (gate)
            {
                pictures.Remove(window);
            }

            var tree = ScreenTreeText.Read(await screen.ReadTree(window, cancellationToken));
            var shown = (step.See is null || tree.Shows(step.See)) && (step.Gone is null || !tree.Shows(step.Gone));
            found.Clear();

            foreach (var name in shown ? names : [])
            {
                var (element, many) = tree.Element(name);

                if (many)
                {
                    return new(ScreenQueueStops.Ambiguous, $"Step {number}: more than one element of the window fits \"{name}\".");
                }

                if (element is null)
                {
                    shown = false;
                    break;
                }

                found[name] = element;
            }

            if (shown)
            {
                return null;
            }

            if (time.GetElapsedTime(began) >= wait || time.GetElapsedTime(started) >= MaxQueueTime)
            {
                return new(ScreenQueueStops.Timeout, $"Step {number} waited {wait.TotalMilliseconds:0} ms and the window did not show what it watches for.");
            }

            await Task.Delay(WatchEvery, time, cancellationToken);
        }
    }

    /// <summary>The step as the job it stands for, checked as that job is.</summary>
    private Checked Inner(LocalScreenQueueJob job, LocalScreenQueueStep step, Dictionary<string, string> found)
    {
        var element = step.On is null ? step.Element : found.GetValueOrDefault(step.On);
        var window = job.Window;

        return step.Do switch
        {
            ScreenQueueActions.Click => Click(new LocalScreenClickJob(
                job.Run, job.Conversation, window, element, step.X, step.Y, step.Button ?? "left", step.Twice, job.Bot)),
            ScreenQueueActions.Type => Type(new LocalScreenTypeJob(job.Run, job.Conversation, window, step.Text ?? string.Empty, element, job.Bot)),
            ScreenQueueActions.Key => Key(new LocalScreenKeyJob(job.Run, job.Conversation, window, step.Keys ?? [], job.Bot), false),
            ScreenQueueActions.Scroll => Scroll(new LocalScreenScrollJob(
                job.Run, job.Conversation, window, step.Direction ?? string.Empty, step.Amount ?? 0, element, step.X, step.Y, job.Bot)),
            ScreenQueueActions.Touch => Touch(window, step.Strokes ?? [], found),
            _ => Idle(window, step.Ms ?? 0),
        };
    }

    private Checked Idle(string window, int milliseconds) =>
        milliseconds is < 1 or > ConnectorLimits.MaxQueueWaitMs
            ? new($"A wait is 1 to {ConnectorLimits.MaxQueueWaitMs} milliseconds.", null)
            : new(
                null,
                cancellationToken => Act(
                    window,
                    [async (_, stopping) =>
                    {
                        await Task.Delay(TimeSpan.FromMilliseconds(milliseconds), time, stopping);
                        return ScreenAct.Done;
                    }],
                    cancellationToken));

    private Checked Touch(string window, IReadOnlyList<LocalScreenStroke> strokes, Dictionary<string, string> found)
    {
        if (strokes.Count is < 1 or > ConnectorLimits.MaxStrokes)
        {
            return new(TouchSentence, null);
        }

        List<ScreenStroke> fingers = [];

        foreach (var stroke in strokes)
        {
            if (stroke?.Points is not { Count: >= 1 and <= ConnectorLimits.MaxStrokePoints } points
                || stroke.Ms < 1 || stroke.StartMs < 0 || stroke.HoldMs < 0
                || (long)stroke.Ms + stroke.StartMs + stroke.HoldMs > ConnectorLimits.MaxTouchMs
                || stroke.HoldMs > 0 && strokes.Count > 1)
            {
                return new(TouchSentence, null);
            }

            List<ScreenTouchPoint> places = [];

            foreach (var point in points)
            {
                if (point is null || !Share(point.Dx) || !Share(point.Dy))
                {
                    return new(TouchSentence, null);
                }

                var element = point.On is null ? point.Element : found.GetValueOrDefault(point.On);

                if (TargetRefusal(window, element, point.X, point.Y, required: false) is { } refusal)
                {
                    return new(refusal, null);
                }

                places.Add(new(new ScreenTarget(element, point.X, point.Y), point.Dx, point.Dy));
            }

            fingers.Add(new(places, stroke.Ms, stroke.StartMs, stroke.HoldMs));
        }

        return new(
            null,
            cancellationToken => Act(
                window,
                [(foreground, stopping) => screen.Touch(window, fingers, foreground, stopping)],
                cancellationToken),
            Listed(window));
    }

    /// <summary>
    /// The queue's result: how far it got and the screen as it is now, read after the last action has had
    /// <see cref="LocalScreenQueueJob.SettleMs"/> to show. A queue the person stopped reads nothing more.
    /// </summary>
    private async Task<LocalJobOutcome> Ended(LocalScreenQueueJob job, int ran, QueueEnd end, CancellationToken cancellationToken)
    {
        if (end.Reason is ConnectorRefusalCodes.Paused or ConnectorRefusalCodes.NeedsPerson)
        {
            return Ok(new LocalScreenQueueResult(ran, end.Stop, end.Note, end.Reason));
        }

        if (end.Reason is null && ran > 0 && await Locked(cancellationToken))
        {
            return Ok(new LocalScreenQueueResult(ran, end.Stop, end.Note, end.Reason));
        }

        if (ran > 0 && job.SettleMs is > 0 and var settle)
        {
            await Task.Delay(TimeSpan.FromMilliseconds(Math.Min(settle, MaxSettleMs)), time, cancellationToken);
        }

        try
        {
            if (job.Picture)
            {
                var ask = new ScreenPictureAsk(
                    Math.Clamp(job.Side ?? ConnectorLimits.MaxPictureSide, ConnectorLimits.MinPictureSide, ConnectorLimits.MaxPictureSide),
                    job.Quality is >= 1 and <= 100 ? job.Quality : null);
                var capture = await screen.Capture(job.Window, ask, cancellationToken);

                if (CanBeSent(capture, ask))
                {
                    lock (gate)
                    {
                        pictures[job.Window] = new ScreenSize(capture.Width, capture.Height);
                    }

                    return new LocalJobOutcome(
                        Json(new LocalScreenQueueResult(ran, end.Stop, end.Note, end.Reason, Cut(capture.Tree), false, capture.Width, capture.Height)),
                        false,
                        capture.Picture);
                }

                return Ok(new LocalScreenQueueResult(ran, end.Stop, end.Note ?? BadPictureSentence, end.Reason));
            }

            lock (gate)
            {
                pictures.Remove(job.Window);
            }

            var tree = await screen.ReadTree(job.Window, cancellationToken);
            return Ok(new LocalScreenQueueResult(
                ran,
                end.Stop,
                end.Note,
                end.Reason,
                string.IsNullOrWhiteSpace(tree) ? null : Cut(tree),
                tree is { Length: > MaxTreeCharacters }));
        }
        catch (ConnectorRefusedException unread)
        {
            // What was done stays done: the result says how far the queue got, and why the screen could not be read.
            return Ok(new LocalScreenQueueResult(ran, end.Stop, end.Note ?? unread.Message, end.Reason));
        }
        catch (Exception exception) when (exception is not OperationCanceledException || !cancellationToken.IsCancellationRequested)
        {
            logger.LogWarning("The screen could not be read after a queue: {Failure}", exception.GetType().Name);
            return Ok(new LocalScreenQueueResult(ran, end.Stop, end.Note ?? FailedSentence, end.Reason));
        }
    }

    /// <summary>Null for an action that was done. Otherwise the computer's sentence and its word for why not.</summary>
    private static QueueEnd? Failure(LocalJobOutcome outcome)
    {
        if (outcome.IsError)
        {
            var error = outcome.Result.Deserialize<LocalJobError>();
            return new(ScreenQueueStops.Refused, error?.Error ?? FailedSentence, error?.Reason);
        }

        var result = outcome.Result.Deserialize<LocalScreenActionResult>();
        return result is { Done: true } ? null : new(ScreenQueueStops.Refused, result?.Note ?? FailedSentence, result?.Reason);
    }

    private static bool WellFormed(LocalScreenQueueStep step) =>
        step.Do is ScreenQueueActions.Click or ScreenQueueActions.Touch or ScreenQueueActions.Type
            or ScreenQueueActions.Key or ScreenQueueActions.Scroll or ScreenQueueActions.Wait
        && step.WaitMs is null or (>= 0 and <= ConnectorLimits.MaxQueueWaitMs)
        && Watchable(step.See) && Watchable(step.Gone) && Watchable(step.On)
        && (step.On is null || step.Element is null && step.X is null && step.Y is null)
        && (step.Strokes ?? []).All(stroke => stroke?.Points is not null
            && stroke.Points.All(point => point is not null && Watchable(point.On) && (point.On is null || point.Element is null && point.X is null)));

    private static bool Watchable(string? text) =>
        text is null
        || text.Length <= ConnectorLimits.MaxWatchCharacters && !string.IsNullOrWhiteSpace(text) && !text.Any(char.IsControl);

    private static bool Watches(LocalScreenQueueStep step) =>
        step.See is not null || step.Gone is not null || NamedByText(step).Any();

    private static IEnumerable<string> NamedByText(LocalScreenQueueStep step) =>
        (step.Strokes ?? [])
            .SelectMany(stroke => stroke.Points)
            .Select(point => point.On)
            .Prepend(step.On)
            .OfType<string>()
            .Distinct(StringComparer.Ordinal);

    private static bool UsesAPoint(LocalScreenQueueStep step) =>
        step.X is not null || step.Y is not null
        || (step.Strokes ?? []).Any(stroke => stroke.Points.Any(point => point.X is not null || point.Y is not null));

    private static bool Share(double part) => double.IsFinite(part) && part is >= -1 and <= 1;

    #endregion

    #region Acting

    /// <summary>
    /// Runs a checked action step by step, in the background first. Before each step it looks whether the person
    /// took the screen back, and a step that types asks where it would land. A step the system cannot do in the background is said in words, or done in the
    /// foreground when the person turned that on. However it ends short of done (stopped, refused, failed or
    /// cancelled), held keys and buttons are let go.
    /// </summary>
    private async Task<LocalJobOutcome> Act(
        string window,
        IEnumerable<Func<bool, CancellationToken, Task<ScreenAct>>> steps,
        CancellationToken cancellationToken,
        Func<CancellationToken, Task<string?>>? landsWhereItMayNot = null)
    {
        using var stop = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        var finished = false;

        lock (gate)
        {
            acting = stop;
        }

        try
        {
            var foreground = false;

            foreach (var step in steps)
            {
                if (await TakenBack(window, stop.Token))
                {
                    return NotDone(TakenBackSentence, ConnectorRefusalCodes.Paused);
                }

                // Each such check is a password field, a field the system cannot tell, or a lock: the person's to end.
                if (landsWhereItMayNot is not null && await landsWhereItMayNot(stop.Token) is { } field)
                {
                    return NotDone(field, ConnectorRefusalCodes.NeedsPerson);
                }

                var came = await step(foreground, stop.Token);

                if (came is ScreenAct.NotInBackground && !foreground)
                {
                    if (!TakeOver)
                    {
                        return NotDone(BackgroundSentence(AppOf(window)));
                    }

                    came = await step(true, stop.Token);
                    foreground = came is ScreenAct.Done;
                    BroughtForward(window, foreground);
                }

                if (came is not ScreenAct.Done)
                {
                    return Error(FailedSentence);
                }
            }

            finished = true;
            return Ok(new LocalScreenActionResult(true));
        }
        catch (OperationCanceledException stopped) when (!cancellationToken.IsCancellationRequested && StoppedByThePerson())
        {
            // Pause stopped the step that was running: that is the person's answer, not a failure.
            logger.LogInformation(stopped, "The person stopped a screen action.");
            return NotDone(TakenBackSentence, ConnectorRefusalCodes.Paused);
        }
        finally
        {
            lock (gate)
            {
                acting = null;
            }

            if (!finished)
            {
                await Release();
            }
        }
    }

    private void BroughtForward(string window, bool forward)
    {
        if (!forward)
        {
            return;
        }

        lock (gate)
        {
            broughtForward = window;
        }
    }

    private async Task Release()
    {
        using var limit = new CancellationTokenSource(ReleaseLimit, time);

        try
        {
            await screen.Release(limit.Token);
        }
        catch (Exception exception)
        {
            // Nothing more can be done here; the job's own answer already says it did not finish.
            logger.LogError("Letting go of held keys and buttons failed: {Failure}", exception.GetType().Name);
        }
    }

    private string AppOf(string window) => Listed(window) is { } known ? NameOf(known) : "That window";

    // An app names itself, so its name is shown as text and nothing else.
    private static string NameOf(ScreenWindow window) => Shown(window.App, "That window");

    private ScreenWindow? Listed(string window)
    {
        lock (gate)
        {
            return listed.GetValueOrDefault(window);
        }
    }

    private void Remember(string window, string text)
    {
        lock (gate)
        {
            var all = $"{typed.GetValueOrDefault(window)}{text}";
            typed[window] = all[Math.Max(0, all.Length - TypedTailCharacters)..];
        }
    }

    /// <summary>
    /// The text in pieces of at most <see cref="ConnectorLimits.TypedChunkCharacters"/>, never splitting a surrogate
    /// pair. A piece ends at a new line or a tab, which can move the keyboard to another field, so the next piece asks
    /// again where it lands.
    /// </summary>
    internal static IEnumerable<string> Chunks(string text)
    {
        for (var start = 0; start < text.Length;)
        {
            var length = Math.Min(ConnectorLimits.TypedChunkCharacters, text.Length - start);

            if (text.IndexOfAny(['\n', '\t'], start, length) is >= 0 and var moves)
            {
                length = moves - start + 1;
            }

            if (length > 1 && start + length < text.Length && char.IsHighSurrogate(text[start + length - 1]))
            {
                length--;
            }

            yield return text.Substring(start, length);
            start += length;
        }
    }

    #endregion

    #region The Person's Yes For An App

    /// <summary>
    /// Null when the person allowed the app: always, or in this conversation. Otherwise the person is asked, at the
    /// first action in the app in a conversation, and the action waits up to <see cref="AnswerWait"/> for the answer,
    /// so a yes lets it go on at once. With no answer by then it is answered with the sentence that says so, and its
    /// next action finds the answer. Where the person chose to be asked once for the whole screen
    /// (<see cref="ScreenChoices.AskOnceForTheScreen"/>), the question is about the screen and not the app.
    /// </summary>
    private async Task<Refusal?> Unanswered(Holder asking, string bot, ScreenCaller caller, ScreenWindow window, CancellationToken cancellationToken)
    {
        var whole = AsksForTheScreen;
        var identity = ScreenLimits.Identity(window.AppId);

        if (identity is null && !whole)
        {
            return new(UnidentifiedAppSentence);
        }

        var app = NameOf(window);
        var subject = whole ? Shown(caller.Computer, "this computer") : app;
        var about = new Asked(asking.Connector, asking.Conversation, whole ? WholeScreenId : identity!);
        var question = new ScreenAppQuestion(subject, about.App, asking.Conversation, caller, bot);
        var (verdict, waiting) = Decide(about, identity, app, subject, question, caller, bot, mayAsk: true);

        if (waiting is null || waitForAnswer <= TimeSpan.Zero)
        {
            return ForThePerson(verdict);
        }

        try
        {
            await waiting.WaitAsync(waitForAnswer, time, cancellationToken);
        }
        catch (TimeoutException unanswered)
        {
            // The prompt stays open; the bot is told the yes is still needed, and its next action finds the answer.
            logger.LogInformation(unanswered, "The person has not answered the prompt yet.");
            return ForThePerson(verdict);
        }

        var (answered, _) = Decide(about, identity, app, subject, question, caller, bot, mayAsk: false);
        return ForThePerson(answered);
    }

    /// <summary>A verdict of <see cref="Decide"/>: every sentence it gives is for the person to answer.</summary>
    private static Refusal? ForThePerson(string? verdict) =>
        verdict is null ? null : new(verdict, ConnectorRefusalCodes.NeedsPerson);

    /// <summary>
    /// What is known now of the person's yes: null when allowed, else the sentence, with the prompt to wait for while
    /// one is open. The prompt is opened here at the first ask, and never while this holds its own state.
    /// </summary>
    private (string? Verdict, Task? Waiting) Decide(
        Asked about,
        string? identity,
        string app,
        string subject,
        ScreenAppQuestion question,
        ScreenCaller caller,
        string bot,
        bool mayAsk)
    {
        var moved = false;
        var first = false;
        (string? Verdict, Task? Waiting) decided;

        lock (gate)
        {
            var known = asked.TryGetValue(about, out var answer);

            // A no the person gave in this conversation holds even where they chose not to be asked.
            if ((identity is not null && alwaysAllowed.Allows(identity)) || answer is ScreenAppAnswer.AllowOnce
                || (!Choices.AskForEachApp && answer is not ScreenAppAnswer.DontAllow))
            {
                moved = !string.Equals(inUse, app, StringComparison.Ordinal);
                inUse = app;
                decided = (null, null);
            }
            else if (answer is ScreenAppAnswer.DontAllow)
            {
                decided = (NotAllowedSentence(caller.Person, subject), null);
            }
            else if (!known && ask is null)
            {
                decided = (CannotAskSentence(subject), null);
            }
            else if (!known && !mayAsk)
            {
                decided = (NeedsYesSentence(bot, subject), null);
            }
            else
            {
                if (!known)
                {
                    first = true;
                    asked[about] = null;
                    answering[about] = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
                }

                decided = (NeedsYesSentence(bot, subject), answering.GetValueOrDefault(about)?.Task);
            }
        }

        if (first)
        {
            // The prompt is the host's code, so it is never called while this holds its own state.
            _ = Ask(about, question);
        }

        if (moved)
        {
            Announce();
        }

        return decided;
    }

    /// <summary>True when the person is asked once per conversation for the whole screen rather than for each app.</summary>
    private bool AsksForTheScreen => Choices is { AskForEachApp: true, AskOnceForTheScreen: true };

    /// <summary>
    /// Shows the prompt and keeps the answer. "Always allow" is kept on the computer; the other two are kept for the
    /// conversation. A prompt that fails or is closed without an answer allows nothing, and the app asks again.
    /// </summary>
    private async Task Ask(Asked about, ScreenAppQuestion question)
    {
        ScreenAppAnswer? answer = null;

        try
        {
            answer = await ask!(question, closing.Token);
        }
        catch (Exception exception)
        {
            logger.LogWarning("Asking the person about an app failed: {Failure}", exception.GetType().Name);
        }

        // "Always allow" for the whole screen is not kept past the conversation: the person turns that on in the app.
        if (answer is ScreenAppAnswer.AlwaysAllow && about.App == WholeScreenId)
        {
            answer = ScreenAppAnswer.AllowOnce;
        }

        TaskCompletionSource? closed;

        lock (gate)
        {
            answering.Remove(about, out closed);

            if (disposed)
            {
                return;
            }

            if (answer is ScreenAppAnswer.AllowOnce or ScreenAppAnswer.DontAllow)
            {
                asked[about] = answer;
            }
            else
            {
                asked.Remove(about);

                if (answer is ScreenAppAnswer.AlwaysAllow)
                {
                    alwaysAllowed.Add(question.AppId, question.App);
                }
            }
        }

        closed?.TrySetResult();

        // "Always allow" changed the list the desktop app shows.
        if (answer is ScreenAppAnswer.AlwaysAllow)
        {
            Announce();
        }
    }

    #endregion

    #region Checks

    private string? WindowRefusal(string? window)
    {
        if (ListedRefusal(window) is { } refusal)
        {
            return refusal;
        }

        var target = Listed(window!)!;

        if (refused.Platform == "android" && Limit(target) is ScreenAppLimit.System or ScreenAppLimit.Itself)
        {
            return $"""
                Bots are never let into {NameOf(target)} on this phone. This applies only to that window.
                Home works here. If offered, use local_key with this window and keys ["super"], then local_windows.
                Read the launcher's dock with local_look, or use local_open by app name if available.
                """;
        }

        return AppRefusal(target);
    }

    /// <summary>Why a window cannot be acted on whatever its app: it is no id, or not in the last list.</summary>
    private string? ListedRefusal(string? window)
    {
        if (!IsId(window))
        {
            return IncompleteSentence;
        }

        return Listed(window) is null ? NotListedSentence : null;
    }

    /// <summary>Why no bot is let into the window's app whatever its person says, or null when they may be asked.</summary>
    private string? AppRefusal(ScreenWindow window) =>
        Limit(window) switch
        {
            ScreenAppLimit.None => null,
            ScreenAppLimit.Unidentified => UnidentifiedAppSentence,
            _ => RefusedAppSentence(NameOf(window)),
        };

    /// <summary>
    /// The limit on a window's app that holds now. The person can turn the refused kinds of app off on this computer
    /// (<see cref="ScreenChoices.RefuseApps"/>), except the ones its system keeps whatever they choose
    /// (<see cref="ScreenLimits.PersonMayLift"/>).
    /// </summary>
    private ScreenAppLimit Limit(ScreenWindow window)
    {
        var limit = refused.AppLimit(window.AppId, window.App);
        return Choices.RefuseApps || !refused.PersonMayLift(limit) ? limit : ScreenAppLimit.None;
    }

    /// <summary>Refuses a text of a refused shape, read together with the end of what was typed there before it.</summary>
    private string? ShapeRefusal(string window, string text)
    {
        if (!Choices.RefuseText)
        {
            return null;
        }

        string before;

        lock (gate)
        {
            before = typed.GetValueOrDefault(window) ?? string.Empty;
        }

        return ScreenLimits.RefusesText(text) || ScreenLimits.RefusesText($"{before}{text}") ? RefusedTextSentence : null;
    }

    /// <summary>
    /// Refuses a refused combination, and a key that would finish typing a refused text one key at a time.
    /// </summary>
    private string? CombinationRefusal(string window, IReadOnlyList<string> keys)
    {
        if (Choices.RefuseKeys && refused.RefusesKeys(keys))
        {
            return RefusedKeysSentence;
        }

        return ScreenLimits.Typed(keys) is { } character ? ShapeRefusal(window, character.ToString()) : null;
    }

    /// <summary>
    /// Why an opening cannot be asked for: it names neither an app nor a link, or both, a name that is not a short
    /// line of text, or a link that is not an absolute web link. <paramref name="link"/> is the link when it is one.
    /// </summary>
    internal static string? OpeningRefusal(string? app, string? link, out Uri? web)
    {
        web = null;
        var named = !string.IsNullOrWhiteSpace(app);
        var linked = !string.IsNullOrWhiteSpace(link);

        if (named == linked)
        {
            return OpenWhatSentence;
        }

        if (named)
        {
            return app!.Trim().Length > ConnectorLimits.MaxAppNameCharacters || app.Any(char.IsControl)
                ? $"The app's name is at most {ConnectorLimits.MaxAppNameCharacters} characters on one line."
                : null;
        }

        if (link!.Length > ConnectorLimits.MaxLinkCharacters
            || link.Any(character => char.IsControl(character) || char.IsWhiteSpace(character))
            || !Uri.TryCreate(link, UriKind.Absolute, out var parsed)
            || parsed.Scheme is not ("https" or "http")
            || string.IsNullOrEmpty(parsed.Host))
        {
            return WebLinkSentence;
        }

        web = parsed;
        return null;
    }

    private static string? ElementRefusal(string? element) =>
        element is null || IsId(element) ? null : IncompleteSentence;

    /// <summary>
    /// An element, or a point inside the last picture of the window, never both. A point with no picture of that
    /// window in this session is refused: there is nothing its pixels could mean.
    /// </summary>
    private string? TargetRefusal(string window, string? element, int? x, int? y, bool required)
    {
        if (ElementRefusal(element) is { } refusal)
        {
            return refusal;
        }

        if (x.HasValue != y.HasValue)
        {
            return "Give both x and y for a point, or neither.";
        }

        if (element is not null && x.HasValue)
        {
            return "Give element, or x and y, not both.";
        }

        if (x is not { } atX || y is not { } atY)
        {
            return required && element is null
                ? "Give element from the window's tree, or both x and y in the last picture's pixels."
                : null;
        }

        lock (gate)
        {
            if (!pictures.TryGetValue(window, out var picture))
            {
                return NoPictureYetSentence;
            }

            return atX < 0 || atX >= picture.Width || atY < 0 || atY >= picture.Height
                ? $"The point ({atX}, {atY}) is outside the window's last picture, which is {picture.Width} by {picture.Height} pixels."
                : null;
        }
    }

    private static string? TextRefusal(string? text)
    {
        if (text is not { Length: > 0 and <= ConnectorLimits.MaxTypedCharacters })
        {
            return $"The text to type is 1 to {ConnectorLimits.MaxTypedCharacters} characters long.";
        }

        return text.Any(character => char.IsControl(character) && character is not '\n' and not '\t')
            ? "The text to type cannot hold control characters other than new lines and tabs."
            : null;
    }

    private static string? KeysRefusal(IReadOnlyList<string>? keys)
    {
        if (keys is not { Count: > 0 and <= ConnectorLimits.MaxKeysAtOnce })
        {
            return $"Press 1 to {ConnectorLimits.MaxKeysAtOnce} keys at once.";
        }

        return keys.All(key => key is not null && ScreenKeys.Names.Contains(key)) ? null : UnknownKeySentence;
    }

    /// <summary>
    /// A PNG, or a JPEG where one was asked for, of at most four mebibytes whose sides are within the longest a picture
    /// may have. Its bytes say which it is, and they must be what the screen said it sent.
    /// </summary>
    private static bool CanBeSent(ScreenCapture? capture, ScreenPictureAsk ask) =>
        capture is { Picture: { Length: <= ConnectorLimits.MaxPictureBytes } picture }
        && PictureFormat.MediaType(picture) is { } format
        && format == capture.MediaType
        && (format == PictureFormat.Png || ask.Quality is not null)
        && capture.Width is >= 1 and <= ConnectorLimits.MaxPictureSide
        && capture.Height is >= 1 and <= ConnectorLimits.MaxPictureSide;

    private static string? Cut(string? tree) =>
        tree is { Length: > MaxTreeCharacters } ? $"{tree[..MaxTreeCharacters]}\n{TreeCutLine}" : tree;

    /// <summary>A window or element id as the server takes one: some text, not too long, with no control character.</summary>
    private static bool IsId([NotNullWhen(true)] string? id) =>
        !string.IsNullOrWhiteSpace(id) && id.Length <= ConnectorLimits.MaxScreenIdCharacters && !id.Any(char.IsControl);

    /// <summary>A root run's or conversation's id: 32 hexadecimal digits.</summary>
    private static bool IsRootId([NotNullWhen(true)] string? id) => id is { Length: 32 } && id.All(char.IsAsciiHexDigit);

    #endregion

    #region Requests And Results

    /// <summary>The request as <typeparamref name="T"/>, or null when it is not one.</summary>
    private T? Read<T>(JsonElement request)
        where T : class
    {
        try
        {
            return request.ValueKind is JsonValueKind.Object ? request.Deserialize<T>() : null;
        }
        catch (JsonException exception)
        {
            // Its message may quote the request, which may hold text to type: only the kind of failure is kept.
            logger.LogWarning("A screen job's request could not be read: {Failure}", exception.GetType().Name);
            return null;
        }
    }

    private static JsonElement Json<T>(T result) => JsonSerializer.SerializeToElement(result);

    private static LocalJobOutcome Ok<T>(T result) => new(Json(result), false);

    private static LocalJobOutcome NotDone(string sentence, string? code = null) =>
        Ok(new LocalScreenActionResult(false, sentence, code));

    private static LocalJobOutcome Error(string sentence, string? code = null) =>
        new(Json(new LocalJobError(sentence, code)), true);

    private static LocalJobOutcome Refused(bool action, string sentence, string? code = null) =>
        action ? NotDone(sentence, code) : Error(sentence, code);

    /// <summary>
    /// A queue that ran nothing answers in a queue's own shape, so the server can tell this computer, which knows the
    /// job and did nothing, from an older one that does not know it.
    /// </summary>
    private static LocalJobOutcome Unqueued(string sentence, string? code = null) =>
        Ok(new LocalScreenQueueResult(0, ScreenQueueStops.Refused, sentence, code));

    #endregion

    #region Nested Types

    /// <summary>The conversation a session belongs to, with the connector that claimed its jobs.</summary>
    private sealed record Holder(Guid Connector, string Conversation);

    /// <summary>A job after its checks: the sentence it is refused with, or the work on the screen it may now do.</summary>
    /// <summary><c>App</c> is the window an action lands in, whose app needs the person's yes; a look and a list have none.</summary>
    private readonly record struct Checked(string? Refusal, Func<CancellationToken, Task<LocalJobOutcome>>? Work, ScreenWindow? App = null);

    /// <summary>An app in a conversation of one space's connector: what the person is asked about once.</summary>
    private readonly record struct Asked(Guid Connector, string Conversation, string App);

    /// <summary>Why a queue ended: a word of <see cref="ScreenQueueStops"/>, the sentence, and the refusal's word.</summary>
    private sealed record QueueEnd(string Stop, string? Note, string? Reason = null);

    /// <summary>A sentence a job is refused with, and the word of <see cref="ConnectorRefusalCodes"/> for it, if any.</summary>
    private sealed record Refusal(string Sentence, string? Code = null);

    #endregion
}
