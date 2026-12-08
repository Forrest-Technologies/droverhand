namespace Drover.Presentation.ViewModels;

/// <summary>
/// One paired computer as the Computers screen shows it: its name, whether it is connected or when it was last seen,
/// its offered folders in full, any per-computer allowances reported by the connector, and the accessible name of its
/// Remove action.
/// </summary>
public sealed record ComputerRow(
    Guid Id,
    string Name,
    string Platform,
    string? Version,
    IReadOnlyList<string> Folders,
    bool Connected,
    string StatusText,
    bool AllowRoutines,
    bool AllowShared,
    IReadOnlyList<string> Allowances,
    string RemoveLabel);


/// <summary>
/// The signed-in person's own computers in this space. Its job: see which of your computers a bot can work on, and
/// add or remove one. The pairing command is built from the origin this client is signed in to; the server never
/// returns a command string. Per-computer switches (routines, shared conversations) are reported read-only here and
/// can only be changed on the computer itself.
/// </summary>
public sealed partial class ComputersViewModel(
    DroverApi api,
    SessionState session,
    TimeProvider time,
    ILogger<ComputersViewModel> logger) : ObservableObject
{
    #region Private Fields

    private int loadGeneration;

    private int pairingGeneration;

    private CancellationTokenSource? pairingWatch;

    private string? pairingCode;

    private DateTimeOffset? pairingExpiresAt;

    private bool pairingExpired;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(State), nameof(IsEmpty))]
    private bool loaded;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(State))]
    private string? loadProblem;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(IsEmpty))]
    private IReadOnlyList<ComputerRow> computers = [];

    [ObservableProperty]
    private string? actionProblem;

    [ObservableProperty]
    private Guid? removingId;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(PairingCommand), nameof(PairingExpired))]
    private bool pairingOpen;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(PairingCommand), nameof(PairingExpired))]
    private bool pairingLoading;

    [ObservableProperty]
    private string? pairingProblem;

    #endregion

    #region Constants

    public const string ScreenTitle = "Computers";

    public const string Job = "See which of your computers a bot can work on, and add or remove one.";

    public const string EmptySentence = "No computers yet. Add one to let a bot work in a folder on it.";

    public const string AddComputerWords = "Add a computer";

    public const string LoadingWords = "Loading your computers.";

    public const string LoadFailedSentence = "Drover could not load your computers.";

    public const string TryAgainWords = "Try again";

    public const string PairingSheetTitle = "Add a computer";

    public const string PairingLoadingWords = "Getting a pairing code.";

    public const string CommandLabel = "Pairing command";

    public const string CopyCommandLabel = "Copy the command";

    public const string PairingInstructions =
        "Run this on that computer, in the folder to share. The code works once, for 10 minutes.";

    public const string PairingPrivacyNotice =
        "What a bot reads or prints there is sent to this server and to the bot's model.";

    public const string PairingExpiredSentence =
        "That code has run out. Add the computer again for a new one.";

    public const string ConnectedWords = "Connected";

    public const string NotConnectedYetWords = "Not connected yet";

    public const string NoFoldersWords = "No folders shared yet.";

    public const string RoutinesAllowedWords = "Routines allowed";

    public const string SharedConversationsAllowedWords = "Shared conversations allowed";

    public const string RemoveWords = "Remove";

    #endregion

    #region Properties

    public ProjectScreenState State => (LoadProblem, Loaded) switch
    {
        ({ }, _) => ProjectScreenState.Failed,
        (_, false) => ProjectScreenState.Loading,
        _ => ProjectScreenState.Ready,
    };

    public bool IsEmpty => Loaded && LoadProblem is null && Computers.Count == 0;

    /// <summary>True once a generated pairing code has reached its expiry time.</summary>
    public bool PairingExpired =>
        pairingCode is not null
        && (pairingExpired || (pairingExpiresAt is { } expires && time.GetUtcNow() >= expires));

    /// <summary>
    /// The one-time pairing command built from the origin the client is signed in to, or null while loading, failed,
    /// closed, or expired.
    /// </summary>
    public string? PairingCommand =>
        pairingCode is { Length: > 0 } code && !PairingExpired
            ? BuildCommand(api.Origin, code)
            : null;

    /// <summary>When the current pairing code expires, if one is active.</summary>
    public DateTimeOffset? PairingExpiresAt => pairingExpiresAt;

    private Guid SpaceId => session.Space?.Id ?? throw new InvalidOperationException("A signed-in person always has a space.");

    #endregion

    #region Public Methods

    public static string BuildCommand(string origin, string code) =>
        $"drover-connector {origin.TrimEnd('/')} {code}";

    public static string RemoveAccessibleName(string computerName) => $"Remove {computerName}";

    public static string CommandAccessibleName(string command) => $"{CommandLabel}: {command}";

    public static string FormatStatus(bool connected, DateTimeOffset? lastSeenAt, DateTimeOffset now)
    {
        if (connected)
        {
            return ConnectedWords;
        }

        if (lastSeenAt is not { } seen)
        {
            return NotConnectedYetWords;
        }

        var ago = now > seen ? now - seen : TimeSpan.Zero;
        return ago switch
        {
            { TotalMinutes: < 1 } => "Last seen just now",
            { TotalMinutes: < 2 } => "Last seen a minute ago",
            { TotalHours: < 1 } => $"Last seen {(int)ago.TotalMinutes} minutes ago",
            { TotalHours: < 2 } => "Last seen an hour ago",
            { TotalDays: < 1 } => $"Last seen {(int)ago.TotalHours} hours ago",
            { TotalDays: < 2 } => "Last seen a day ago",
            { TotalDays: < 30 } => $"Last seen {(int)ago.TotalDays} days ago",
            _ => $"Last seen {seen.ToLocalTime().ToString("d MMM, HH:mm", CultureInfo.CurrentCulture)}",
        };
    }

    public bool IsRemoving(Guid connectorId) => RemovingId == connectorId;

    public async Task Open()
    {
        try
        {
            if (await session.Load() is not null)
            {
                await Load();
            }
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "A request to the server failed on the {Screen} screen", nameof(ComputersViewModel));
            LoadProblem = Failures.Sentence(exception);
        }
    }

    public async Task Load()
    {
        var ticket = ++loadGeneration;
        LoadProblem = null;
        ActionProblem = null;

        try
        {
            var found = await api.ListConnectors(SpaceId);
            if (ticket == loadGeneration)
            {
                var now = time.GetUtcNow();
                Computers = [.. found.Select(connector => ToRow(connector, now))];
                Loaded = true;
            }
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            if (ticket != loadGeneration)
            {
                return;
            }

            logger.LogWarning(exception, "A request to the server failed on the {Screen} screen", nameof(ComputersViewModel));
            LoadProblem = Failures.Sentence(exception);
        }
    }

    /// <summary>Opens the pairing sheet and asks the server for a one-time pairing code.</summary>
    public async Task AddComputer()
    {
        var ticket = ++pairingGeneration;
        CancelPairingWatch();
        pairingCode = null;
        pairingExpiresAt = null;
        pairingExpired = false;
        PairingProblem = null;
        ActionProblem = null;
        PairingOpen = true;
        PairingLoading = true;
        NotifyPairingChanged();

        try
        {
            var pairing = await api.CreateConnectorPairing(SpaceId);
            if (ticket != pairingGeneration)
            {
                return;
            }

            pairingCode = pairing.Code;
            pairingExpiresAt = pairing.ExpiresAt;
            pairingExpired = time.GetUtcNow() >= pairing.ExpiresAt;
            PairingLoading = false;
            NotifyPairingChanged();

            if (!pairingExpired)
            {
                StartPairingWatch(ticket, pairing.ExpiresAt);
            }
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            if (ticket != pairingGeneration)
            {
                return;
            }

            logger.LogWarning(exception, "A request to the server failed on the {Screen} screen", nameof(ComputersViewModel));
            PairingLoading = false;
            PairingProblem = Failures.Sentence(exception);
            NotifyPairingChanged();
        }
    }

    public void ClosePairing()
    {
        pairingGeneration++;
        CancelPairingWatch();
        pairingCode = null;
        pairingExpiresAt = null;
        pairingExpired = false;
        PairingProblem = null;
        PairingLoading = false;
        PairingOpen = false;
        NotifyPairingChanged();
    }

    public async Task Remove(Guid connectorId)
    {
        if (RemovingId == connectorId)
        {
            return;
        }

        RemovingId = connectorId;
        ActionProblem = null;

        try
        {
            await api.RemoveConnector(SpaceId, connectorId);
            Computers = [.. Computers.Where(row => row.Id != connectorId)];
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "A request to the server failed on the {Screen} screen", nameof(ComputersViewModel));
            ActionProblem = Failures.Sentence(exception);
        }
        finally
        {
            if (RemovingId == connectorId)
            {
                RemovingId = null;
            }
        }
    }

    /// <summary>Drops in-flight loads and cancels any active code-expiry timer when leaving the screen.</summary>
    public void Leave()
    {
        loadGeneration++;
        pairingGeneration++;
        CancelPairingWatch();
    }

    #endregion

    #region Private Methods

    private static ComputerRow ToRow(ConnectorSummary connector, DateTimeOffset now)
    {
        List<string> allowances = [];
        if (connector.AllowRoutines)
        {
            allowances.Add(RoutinesAllowedWords);
        }

        if (connector.AllowShared)
        {
            allowances.Add(SharedConversationsAllowedWords);
        }

        List<string> folders =
        [
            .. connector.Folders.Select(folder => string.IsNullOrWhiteSpace(folder.Path) ? folder.Name : folder.Path),
        ];

        return new ComputerRow(
            connector.Id,
            connector.Name,
            connector.Platform,
            connector.Version,
            folders,
            connector.Connected,
            FormatStatus(connector.Connected, connector.LastSeenAt, now),
            connector.AllowRoutines,
            connector.AllowShared,
            allowances,
            RemoveAccessibleName(connector.Name));
    }

    private void StartPairingWatch(int ticket, DateTimeOffset expiresAt)
    {
        var watch = new CancellationTokenSource();
        pairingWatch = watch;
        _ = WatchPairingExpiry(ticket, expiresAt, watch.Token);
    }

    private async Task WatchPairingExpiry(int ticket, DateTimeOffset expiresAt, CancellationToken cancellationToken)
    {
        var remaining = expiresAt - time.GetUtcNow();
        if (remaining > TimeSpan.Zero)
        {
            try
            {
                await Task.Delay(remaining, time, cancellationToken);
            }
            catch (OperationCanceledException stopped) when (cancellationToken.IsCancellationRequested)
            {
                logger.LogDebug(stopped, "The pairing code expiry watch stopped");
                return;
            }
        }

        if (!cancellationToken.IsCancellationRequested && ticket == pairingGeneration && PairingOpen)
        {
            pairingExpired = true;
            NotifyPairingChanged();
        }
    }

    private void CancelPairingWatch()
    {
        if (pairingWatch is { } existing)
        {
            pairingWatch = null;
            existing.Cancel();
            existing.Dispose();
        }
    }

    private void NotifyPairingChanged()
    {
        OnPropertyChanged(nameof(PairingCommand));
        OnPropertyChanged(nameof(PairingExpired));
        OnPropertyChanged(nameof(PairingExpiresAt));
    }

    #endregion
}
