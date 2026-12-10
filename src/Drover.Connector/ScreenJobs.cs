namespace Drover.Connector;

/// <summary>
/// Every screen job on this computer passes through here, whichever space's connector claimed it, so a host makes one
/// and hands it to each <see cref="ConnectorLoop"/>. It holds what belongs to the computer: the one screen session and
/// the root run that holds it, Pause, and "Let bots take over the screen". Before <see cref="IScreen"/> is called it
/// checks the job again, whatever the server sent: the window was listed in this session, the point is inside the
/// last picture of that window, the keys are from the fixed list and the text is within the limit. A job for a paused
/// screen, or from a run that does not hold the session, never reaches the screen. What the screen shows comes back
/// as data and is never read here. Neither a picture nor typed text is logged or written anywhere.
/// </summary>
public sealed class ScreenJobs(IScreen screen, ILogger logger, TimeProvider? clock = null) : IDisposable
{
    #region Private Fields

    private readonly Lock gate = new();

    /// <summary>One screen job runs at a time: there is one pointer and one keyboard.</summary>
    private readonly SemaphoreSlim turn = new(1, 1);

    private readonly TimeProvider time = clock ?? TimeProvider.System;

    /// <summary>The windows of the session's last list, by id.</summary>
    private readonly Dictionary<string, LocalScreenWindow> listed = [];

    /// <summary>The size of the last picture of each listed window, which a point is checked against.</summary>
    private readonly Dictionary<string, ScreenSize> pictures = [];

    private Holder? holder;

    private DateTimeOffset lastJobAt;

    private int running;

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

    public const string TreeCutLine = "(The rest of the tree was left out.)";

    /// <summary>The most characters of a window's tree that are sent, so a result stays within what the server takes.</summary>
    public const int MaxTreeCharacters = 200_000;

    /// <summary>How long after its last screen job a session ends.</summary>
    public static readonly TimeSpan SessionIdle = TimeSpan.FromSeconds(120);

    /// <summary>The longest letting go of held keys and buttons may take.</summary>
    public static readonly TimeSpan ReleaseLimit = TimeSpan.FromSeconds(10);

    private static readonly byte[] pngSignature = [0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A];

    #endregion

    #region Properties

    /// <summary>
    /// "Let bots take over the screen": when on, an action the system cannot do in the background brings its window
    /// forward and acts there. Off unless the person turns it on.
    /// </summary>
    public bool TakeOver { get; set; }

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

    #endregion

    #region Public Methods

    public static bool IsScreenJob(string kind) =>
        kind is ConnectorJobKinds.ScreenWindows or ConnectorJobKinds.ScreenLook or ConnectorJobKinds.ScreenClick
            or ConnectorJobKinds.ScreenType or ConnectorJobKinds.ScreenKey or ConnectorJobKinds.ScreenScroll;

    public static string InUseSentence(string computer) => $"{computer}'s screen is in use by another conversation.";

    public static string PausedSentence(string person, string computer) => $"{person} paused the screen of {computer}.";

    public static string LockedSentence(string computer) => $"{computer} is locked.";

    public static string BackgroundSentence(string app) => $"{app} cannot be used in the background.";

    /// <summary>The screen as a connector reports it in its state: the primary display and this computer's system.</summary>
    public async Task<ConnectorScreenItem> Offered(CancellationToken cancellationToken)
    {
        var size = await screen.Size(cancellationToken);
        return new ConnectorScreenItem(size.Width, size.Height, LocalProcess.Platform);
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
    }

    /// <summary>Only the person resumes, from the app.</summary>
    public void Resume()
    {
        lock (gate)
        {
            paused = false;
            takenBackUnsaid = false;
        }
    }

    /// <summary>
    /// Does one screen job for <paramref name="caller"/>. A paused screen and a session another run holds are
    /// answered at once. An action the computer refuses answers <c>done</c> false with a sentence; a refused look or
    /// list, and anything that fails, is an error result.
    /// </summary>
    public async Task<LocalJobOutcome> Do(string kind, JsonElement request, ScreenCaller caller, CancellationToken cancellationToken)
    {
        var action = kind is not (ConnectorJobKinds.ScreenWindows or ConnectorJobKinds.ScreenLook);

        if (Read<LocalScreenJob>(request) is not { } job || !IsRootId(job.Run) || !IsRootId(job.Conversation))
        {
            return Refused(action, IncompleteSentence);
        }

        var asking = new Holder(caller.Connector, job.Run.ToLowerInvariant(), job.Conversation.ToLowerInvariant());

        if (Enter(asking, caller, action) is { } busy)
        {
            return Refused(action, busy);
        }

        try
        {
            await turn.WaitAsync(cancellationToken);

            try
            {
                return await Run(kind, request, asking, caller, action, cancellationToken);
            }
            finally
            {
                turn.Release();
            }
        }
        finally
        {
            Leave();
        }
    }

    public void Dispose() => turn.Dispose();

    #endregion

    #region Session And Pause

    /// <summary>
    /// Lets the job into the session, or says at once why not. A session starts at the first job of a root run and
    /// ends <see cref="SessionIdle"/> after its last; until then no other run, conversation or connector gets in.
    /// </summary>
    private string? Enter(Holder asking, ScreenCaller caller, bool action)
    {
        lock (gate)
        {
            if (WhilePaused(asking, caller, action) is { } stopped)
            {
                return stopped;
            }

            var now = time.GetUtcNow();

            if (holder is not null && running == 0 && now - lastJobAt >= SessionIdle)
            {
                EndSession();
            }

            holder ??= asking;

            if (holder != asking)
            {
                return InUseSentence(caller.Computer);
            }

            running++;
            lastJobAt = now;
            return null;
        }
    }

    private void Leave()
    {
        lock (gate)
        {
            running--;
            lastJobAt = time.GetUtcNow();
        }
    }

    private void EndSession()
    {
        holder = null;
        listed.Clear();
        pictures.Clear();
        broughtForward = null;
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

        lock (gate)
        {
            if (!string.Equals(focused, broughtForward, StringComparison.Ordinal))
            {
                broughtForward = null;
            }

            // Focus on the bot's window is the person's unless the bot's own foreground action put it there.
            paused = paused || (string.Equals(focused, window, StringComparison.Ordinal) && broughtForward is null);
            takenBackUnsaid = takenBackUnsaid && !paused;
            return paused;
        }
    }

    #endregion

    #region Jobs

    private async Task<LocalJobOutcome> Run(
        string kind,
        JsonElement request,
        Holder asking,
        ScreenCaller caller,
        bool action,
        CancellationToken cancellationToken)
    {
        try
        {
            // The person may have paused the screen while this job waited its turn.
            if (WhilePaused(asking, caller, action) is { } stopped)
            {
                return Refused(action, stopped);
            }

            var job = kind switch
            {
                ConnectorJobKinds.ScreenWindows => new Checked(null, Windows),
                ConnectorJobKinds.ScreenLook => Look(Read<LocalScreenLookJob>(request)),
                ConnectorJobKinds.ScreenClick => Click(Read<LocalScreenClickJob>(request)),
                ConnectorJobKinds.ScreenType => Type(Read<LocalScreenTypeJob>(request)),
                ConnectorJobKinds.ScreenKey => Key(Read<LocalScreenKeyJob>(request)),
                ConnectorJobKinds.ScreenScroll => Scroll(Read<LocalScreenScrollJob>(request)),
                _ => new Checked($"This connector does not do {kind} jobs. Update the connector on this computer.", null),
            };

            // Everything above read the job only. The screen is first touched below, by a job that passed.
            if (job.Refusal is not null || job.Work is null)
            {
                return Refused(action, job.Refusal ?? IncompleteSentence);
            }

            if (await screen.Locked(cancellationToken))
            {
                return Refused(action, LockedSentence(caller.Computer));
            }

            return await job.Work(cancellationToken);
        }
        catch (ConnectorRefusedException refusal)
        {
            return Refused(action, refusal.Message);
        }
        catch (Exception exception) when (exception is not OperationCanceledException || !cancellationToken.IsCancellationRequested)
        {
            // The message may quote what was typed or what the screen showed, so only the kind of failure is kept.
            logger.LogWarning("A screen job failed: {Failure}", exception.GetType().Name);
            return Error(FailedSentence);
        }
    }

    private async Task<LocalJobOutcome> Windows(CancellationToken cancellationToken)
    {
        var windows = await screen.Windows(cancellationToken);

        lock (gate)
        {
            listed.Clear();

            foreach (var window in windows.Where(window => IsId(window.Id)))
            {
                listed[window.Id] = window;
            }

            foreach (var gone in pictures.Keys.Where(id => !listed.ContainsKey(id)).ToList())
            {
                pictures.Remove(gone);
            }

            return Ok(new LocalScreenWindowsResult([.. listed.Values]));
        }
    }

    private Checked Look(LocalScreenLookJob? job)
    {
        if (job is null)
        {
            return new(IncompleteSentence, null);
        }

        return job.Window is not null && WindowRefusal(job.Window) is { } refusal
            ? new(refusal, null)
            : new(null, stopping => Look(job.Window, stopping));
    }

    /// <summary>
    /// The picture, with the window's tree as text. The picture goes out beside the result and is kept nowhere; only
    /// its size is remembered, to check a later point against.
    /// </summary>
    private async Task<LocalJobOutcome> Look(string? window, CancellationToken cancellationToken)
    {
        var capture = await screen.Capture(window, cancellationToken);

        if (!CanBeSent(capture))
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
        return new(null, cancellationToken => Act(
            job.Window,
            [(foreground, stopping) => screen.Click(job.Window, target, pressed, job.Twice, foreground, stopping)],
            cancellationToken));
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

        if ((WindowRefusal(job.Window) ?? ElementRefusal(job.Element) ?? TextRefusal(job.Text)) is { } refusal)
        {
            return new(refusal, null);
        }

        return new(null, cancellationToken => Act(
            job.Window,
            Chunks(job.Text).Select<string, Func<bool, CancellationToken, Task<ScreenAct>>>(
                chunk => (foreground, stopping) => screen.Type(job.Window, job.Element, chunk, foreground, stopping)),
            cancellationToken));
    }

    private Checked Key(LocalScreenKeyJob? job)
    {
        if (job is null)
        {
            return new(IncompleteSentence, null);
        }

        if ((WindowRefusal(job.Window) ?? KeysRefusal(job.Keys)) is { } refusal)
        {
            return new(refusal, null);
        }

        List<string> keys = [.. job.Keys];
        return new(null, cancellationToken => Act(
            job.Window,
            [(foreground, stopping) => screen.Key(job.Window, keys, foreground, stopping)],
            cancellationToken));
    }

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

        if (job.Direction is not ("up" or "down"))
        {
            return new("The direction is up or down.", null);
        }

        if (job.Amount is < 1 or > ConnectorLimits.MaxScrollClicks)
        {
            return new($"Scroll by 1 to {ConnectorLimits.MaxScrollClicks}.", null);
        }

        var target = new ScreenTarget(job.Element, job.X, job.Y);
        return new(null, cancellationToken => Act(
            job.Window,
            [(foreground, stopping) => screen.Scroll(job.Window, target, job.Direction == "up", job.Amount, foreground, stopping)],
            cancellationToken));
    }

    #endregion

    #region Acting

    /// <summary>
    /// Runs a checked action step by step, in the background first. Before each step it looks whether the person
    /// took the screen back. A step the system cannot do in the background is said in words, or done in the
    /// foreground when the person turned that on. However it ends short of done (stopped, refused, failed or
    /// cancelled), held keys and buttons are let go.
    /// </summary>
    private async Task<LocalJobOutcome> Act(
        string window,
        IEnumerable<Func<bool, CancellationToken, Task<ScreenAct>>> steps,
        CancellationToken cancellationToken)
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
                    return NotDone(TakenBackSentence);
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
            return NotDone(TakenBackSentence);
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

    private string AppOf(string window)
    {
        lock (gate)
        {
            return listed.TryGetValue(window, out var known) && !string.IsNullOrWhiteSpace(known.App) ? known.App : "That window";
        }
    }

    /// <summary>The text in pieces of at most <see cref="ConnectorLimits.TypedChunkCharacters"/>, never splitting a surrogate pair.</summary>
    internal static IEnumerable<string> Chunks(string text)
    {
        for (var start = 0; start < text.Length;)
        {
            var length = Math.Min(ConnectorLimits.TypedChunkCharacters, text.Length - start);

            if (length > 1 && start + length < text.Length && char.IsHighSurrogate(text[start + length - 1]))
            {
                length--;
            }

            yield return text.Substring(start, length);
            start += length;
        }
    }

    #endregion

    #region Checks

    private string? WindowRefusal(string? window)
    {
        if (!IsId(window))
        {
            return IncompleteSentence;
        }

        lock (gate)
        {
            return listed.ContainsKey(window) ? null : NotListedSentence;
        }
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

    /// <summary>A PNG of at most four mebibytes whose sides are within the longest a picture may have.</summary>
    private static bool CanBeSent(ScreenCapture? capture) =>
        capture is { Picture: { Length: <= ConnectorLimits.MaxPictureBytes } picture }
        && picture.AsSpan().StartsWith(pngSignature)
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

    private static LocalJobOutcome NotDone(string sentence) => Ok(new LocalScreenActionResult(false, sentence));

    private static LocalJobOutcome Error(string sentence) => new(Json(new LocalJobError(sentence)), true);

    private static LocalJobOutcome Refused(bool action, string sentence) => action ? NotDone(sentence) : Error(sentence);

    #endregion

    #region Nested Types

    /// <summary>The root run a session belongs to, with its conversation and the connector that claimed its jobs.</summary>
    private sealed record Holder(Guid Connector, string Run, string Conversation);

    /// <summary>A job after its checks: the sentence it is refused with, or the work on the screen it may now do.</summary>
    private readonly record struct Checked(string? Refusal, Func<CancellationToken, Task<LocalJobOutcome>>? Work);

    #endregion
}
