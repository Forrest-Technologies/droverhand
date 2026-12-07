namespace Drover.Ui.Session;

/// <summary>
/// Who is signed in, asked of the server once and kept for the life of the app.
/// </summary>
public sealed class SessionState(DroverApi api, ShareInbox inbox)
{
    #region Private Fields

    private bool loaded;

    private long openGeneration;

    private Guid? chosen;

    #endregion

    #region Properties

    public SessionResponse? Current { get; private set; }

    /// <summary>
    /// The space the screens work in. A person's own space comes first, unless they were sent into another they belong
    /// to, as a tapped notification does, which holds until they sign out or the app starts again.
    /// </summary>
    public SpaceSummary? Space => Current?.Spaces is [var first, ..] spaces
        ? spaces.FirstOrDefault(space => space.Id == chosen) ?? spaces.FirstOrDefault(space => space.Kind == "personal") ?? first
        : null;

    public event Action? Changed;

    /// <summary>
    /// The largest file the signed-in server takes, as the app last read it in some conversation. Nothing until a
    /// conversation has read the rules: a share copied with no limit goes ahead whole, and the server refuses it.
    /// </summary>
    public long? MaxFileBytes { get; private set; }

    /// <summary>
    /// True when the screen last opened could not reach the server. The screen's gate says so, with a way to try
    /// again.
    /// </summary>
    public bool Unreachable { get; private set; }

    /// <summary>Raised when a screen could not reach the server, or a screen is opened again.</summary>
    public event Action? ReachChanged;

    #endregion

    #region Public Methods

    /// <summary>
    /// Works in the space a conversation is in. A space the person is not a member of is ignored when it is read, so
    /// an address cannot take them into one. Naming none, or their own, goes back to their own space.
    /// </summary>
    public void ChooseSpace(Guid? space)
    {
        if (chosen != space)
        {
            chosen = space;
            Changed?.Invoke();
        }
    }

    public async Task<SessionResponse?> Load(CancellationToken cancellationToken = default)
    {
        if (!loaded)
        {
            Current = await api.GetSession(cancellationToken);
            loaded = true;
            Changed?.Invoke();
        }

        return Current;
    }

    /// <summary>Where a person with no session belongs: first-run setup while it is open, sign-in after.</summary>
    public async Task<string> FindEntryAddress(CancellationToken cancellationToken = default) =>
        await api.GetSetupStatus(cancellationToken) is null ? Addresses.SignIn : Addresses.Setup;

    /// <summary>
    /// Opens a screen. A request that fails on the way is kept in <see cref="Unreachable"/> for the screen's gate to
    /// show, instead of escaping into the platform, where nothing catches it and the app closes.
    /// </summary>
    public async Task OpenScreen(Func<Task> open, ILogger logger)
    {
        var generation = Interlocked.Increment(ref openGeneration);
        SetUnreachable(false);
        try
        {
            await open();
        }
        catch (Exception exception) when (Failures.IsUnreachable(exception))
        {
            logger.LogWarning(
                "A screen could not reach the server while it opened ({ExceptionType}, {StatusCode})",
                exception.GetType().Name,
                StatusCodeOf(exception));
            if (Volatile.Read(ref openGeneration) == generation)
            {
                SetUnreachable(true);
            }
        }
    }

    /// <summary>
    /// Opens a screen from the native shell's fire-and-forget navigation callback. Unreachable failures trigger the
    /// offline gate via <see cref="OpenScreen"/>; server refusals and unreadable answers that a screen did not catch
    /// itself are logged and stopped here so they cannot escape to the platform handler and close the app.
    /// </summary>
    public async Task OpenAtNavigationBoundary(Func<Task> open, ILogger logger)
    {
        try
        {
            await OpenScreen(open, logger);
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(
                "A screen stopped opening because the server refused the request ({ExceptionType}, {StatusCode})",
                exception.GetType().Name,
                StatusCodeOf(exception));
        }
    }

    public void Begin(SessionResponse session)
    {
        Current = session;
        chosen = null;
        loaded = true;
        MaxFileBytes = null;
        // A share waiting for the person who left must not reach the one who signs in now.
        inbox.Reset();
        Changed?.Invoke();
    }

    public async Task End(CancellationToken cancellationToken = default)
    {
        await api.SignOut(cancellationToken);
        Current = null;
        chosen = null;
        MaxFileBytes = null;
        inbox.Reset();
        Changed?.Invoke();
    }

    /// <summary>The app read the server's file rules, so a share copied next knows the limit.</summary>
    public void RememberFileLimit(long maxFileBytes) => MaxFileBytes = maxFileBytes;

    #endregion

    #region Private Methods

    private static int? StatusCodeOf(Exception exception) => exception switch
    {
        DroverApiException refusal => (int)refusal.StatusCode,
        HttpRequestException { StatusCode: { } status } => (int)status,
        _ => null,
    };

    private void SetUnreachable(bool unreachable)
    {
        Unreachable = unreachable;
        ReachChanged?.Invoke();
    }

    #endregion
}
