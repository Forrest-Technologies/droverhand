namespace Drover.Native.Platform;

/// <summary>
/// The desktop app as one of the person's computers. The first folder offered pairs this computer with the person's
/// own session: the app asks the server for a pairing code and hands it straight to the connector, so no code is ever
/// shown. The connector's token, its folders and the two switches are kept in the app's secure storage, never in a
/// file, under the space they belong to. One connector runs for each space while the app is open and the person who
/// paired it is signed in to the same server; signing out, or closing the app, stops every one, and with them every
/// agent program they started. The computer's screen is the one <see cref="DesktopScreen"/> beside it: every space's
/// connector is handed its screen jobs, and is started again when the screen is turned on or off, so each reports it.
/// </summary>
internal sealed class DesktopConnector : IThisComputer, IDisposable
{
    #region Private Fields

    private readonly DroverApi api;

    private readonly SessionState session;

    private readonly ISecureStorage storage;

    private readonly Func<Task<string?>> pickFolder;

    private readonly Func<Uri, HttpClient> connect;

    private readonly ILogger<DesktopConnector> logger;

    private readonly string? version;

    private readonly DesktopScreen? thisScreen;

    private readonly Lock gate = new();

    // Made on the interface thread, so a change found by a running connector is told to the screen there.
    private readonly SynchronizationContext? screen = SynchronizationContext.Current;

    private readonly Dictionary<Guid, Serving> serving = [];

    private readonly Dictionary<Guid, ThisComputerState> states = [];

    private Guid? servingFor;

    private bool disposed;

    #endregion

    #region Constants

    public const string SpacesKey = "drover.connector.spaces";

    public const string PickerSentence = "The system's folder picker could not be opened.";

    public const string GoneSentence = "This computer was removed in Drover. Let bots work on it again to pair it again.";

    /// <summary>How long closing the app waits for the connectors to stop the agent programs they started.</summary>
    public static readonly TimeSpan StopWithin = TimeSpan.FromSeconds(5);

    private static readonly JsonSerializerOptions json = JsonSerializerOptions.Web;

    #endregion

    #region Constructors

    public DesktopConnector(
        DroverApi api,
        SessionState session,
        ISecureStorage storage,
        Func<Task<string?>> pickFolder,
        Func<Uri, HttpClient> connect,
        ILogger<DesktopConnector> logger,
        string? version,
        DesktopScreen? thisScreen = null)
    {
        this.api = api;
        this.session = session;
        this.storage = storage;
        this.pickFolder = pickFolder;
        this.connect = connect;
        this.logger = logger;
        this.version = version;
        this.thisScreen = thisScreen;
        thisScreen?.Changed += Tell;
        thisScreen?.Reconnect = Reconnect;
        session.Changed += OnSessionChanged;
    }

    #endregion

    #region Properties

    public event Action? Changed;

    /// <summary>The spaces whose connector is running now.</summary>
    public IReadOnlyList<Guid> Running
    {
        get
        {
            lock (gate)
            {
                return [.. serving.Where(entry => !entry.Value.Task.IsCompleted).Select(entry => entry.Key)];
            }
        }
    }

    private Uri Origin => new(api.Origin);

    #endregion

    #region Public Methods

    /// <summary>Starts the connector of every space the signed-in person paired on this server. Safe to call again.</summary>
    public async Task Resume()
    {
        var person = session.Current?.UserId;
        if (person is null)
        {
            await StopAll();
            return;
        }

        if (servingFor is { } before && before != person)
        {
            await StopAll();
        }

        servingFor = person;
        if (thisScreen is not null)
        {
            // Before the connectors start, so each reports the screen from its first state on.
            await thisScreen.Open(person.Value);
        }

        foreach (var spaceId in await Spaces())
        {
            if (await Read(spaceId) is not { } kept || kept.UserId != person)
            {
                continue;
            }

            if (await new SecureTokenStore(storage, CredentialKey(spaceId)).Load(CancellationToken.None) is not { } credential
                || !SameServer(credential.Origin))
            {
                continue;
            }

            Show(spaceId, StateOf(kept, credential));
            bool running;
            lock (gate)
            {
                running = serving.TryGetValue(spaceId, out var current) && !current.Task.IsCompleted;
            }

            if (!running)
            {
                Start(spaceId, kept, credential);
            }
        }
    }

    /// <summary>Stops every connector and waits for each to stop the programs it started.</summary>
    public async Task StopAll()
    {
        List<Serving> stopping;
        lock (gate)
        {
            stopping = [.. serving.Values];
            serving.Clear();
            states.Clear();
        }

        servingFor = null;
        foreach (var entry in stopping)
        {
            await entry.Stop.CancelAsync();
        }

        await Task.WhenAll(stopping.Select(entry => entry.Task)).ConfigureAwait(ConfigureAwaitOptions.SuppressThrowing);
        if (thisScreen is not null)
        {
            await thisScreen.Close();
        }

        Tell();
    }

    #endregion

    #region Interface Implementations

    public ThisComputerState State(Guid spaceId)
    {
        lock (gate)
        {
            return states.GetValueOrDefault(spaceId) ?? ThisComputerState.NotShared;
        }
    }

    public async Task AddFolder(Guid spaceId)
    {
        if (session.Current?.UserId is not { } person)
        {
            return;
        }

        if (thisScreen is not null && servingFor is null)
        {
            // The app was opened by somebody already signed in: their screen switches are read before they pair.
            servingFor = person;
            await thisScreen.Open(person);
        }

        try
        {
            if (await pickFolder() is not { Length: > 0 } picked)
            {
                return;
            }

            Show(spaceId, State(spaceId) with { Busy = true, Problem = null });
            // What another person signed in here kept for this space is not theirs to build on.
            var kept = await Read(spaceId) is { } found && found.UserId == person ? found : null;
            var folders = (kept?.Folders ?? []).Append(System.IO.Path.GetFullPath(picked)).Distinct(StringComparer.Ordinal).ToList();
            var guard = Guard(folders);
            var credential = kept is null ? null : await new SecureTokenStore(storage, CredentialKey(spaceId)).Load(CancellationToken.None);

            if (kept is null || credential is null || !SameServer(credential.Origin))
            {
                credential = await Pair(spaceId);
                kept = new KeptSettings(person, [], AllowRoutines: false, AllowShared: false);
            }

            await Change(spaceId, kept with { Folders = [.. guard.Folders.Select(folder => folder.Path)] }, credential);
        }
        catch (Exception exception) when (exception is ConnectorRefusedException || Failures.IsReportable(exception))
        {
            logger.LogWarning(exception, "This computer could not be offered to the bots of a space");
            Show(spaceId, State(spaceId) with { Busy = false, Problem = Sentence(exception) });
        }
        catch (Exception exception) when (exception is InvalidOperationException or NotSupportedException or UnauthorizedAccessException)
        {
            logger.LogWarning(exception, "The system's folder picker could not be opened");
            Show(spaceId, State(spaceId) with { Busy = false, Problem = PickerSentence });
        }
        catch (IOException exception)
        {
            logger.LogWarning(exception, "A folder of this computer could not be read");
            Show(spaceId, State(spaceId) with { Busy = false, Problem = Sentence(exception) });
        }
    }

    public Task RemoveFolder(Guid spaceId, string folder) =>
        Update(spaceId, kept => kept with { Folders = [.. kept.Folders.Where(path => !string.Equals(path, folder, StringComparison.Ordinal))] });

    public Task SetAllowRoutines(Guid spaceId, bool allowed) =>
        Update(spaceId, kept => kept with { AllowRoutines = allowed });

    public Task SetAllowShared(Guid spaceId, bool allowed) =>
        Update(spaceId, kept => kept with { AllowShared = allowed });

    public async Task StopSharing(Guid spaceId)
    {
        Show(spaceId, State(spaceId) with { Busy = true, Problem = null });
        await StopServing(spaceId);
        var store = new SecureTokenStore(storage, CredentialKey(spaceId));

        if (await store.Load(CancellationToken.None) is { } credential)
        {
            using var http = connect(credential.Origin);
            using var connector = new ConnectorApi(http, store, TimeProvider.System);
            try
            {
                await connector.RemoveSelf(CancellationToken.None);
            }
            catch (Exception exception) when (exception is HttpRequestException or ConnectorRemovedException)
            {
                // The server keeps the row until the person removes it there; this computer forgets it either way.
                logger.LogWarning(exception, "The server could not be told that this computer stopped");
            }
        }

        await Forget(spaceId);
    }

    public ThisScreenState Screen => thisScreen?.State ?? ThisScreenState.None;

    public Task CheckScreen() => thisScreen?.Check() ?? Task.CompletedTask;

    public Task FixScreen(ScreenFix fix) => thisScreen?.Fix(fix) ?? Task.CompletedTask;

    public Task TestScreen() => thisScreen?.Test() ?? Task.CompletedTask;

    public Task SetAllowScreen(bool allowed) => thisScreen?.SetAllowed(allowed) ?? Task.CompletedTask;

    public Task SetTakeOver(bool allowed) => thisScreen?.SetTakeOver(allowed) ?? Task.CompletedTask;

    public Task SetScreenFreedom(ScreenFreedom freedom, bool allowed) => thisScreen?.SetFreedom(freedom, allowed) ?? Task.CompletedTask;

    public void PauseScreen() => thisScreen?.Pause();

    public void ResumeScreen() => thisScreen?.Resume();

    public void RemoveAllowedApp(string id) => thisScreen?.RemoveApp(id);

    public void AnswerApp(Guid request, ScreenAppChoice? choice) => thisScreen?.Answer(request, choice);

    /// <summary>
    /// Stops every connector when the app closes. The process ends right after, so this waits, a few seconds at most,
    /// for each connector to stop the agent programs it started; a wait that cannot use await is the one way to do it.
    /// </summary>
    public void Dispose()
    {
        if (disposed)
        {
            return;
        }

        disposed = true;
        session.Changed -= OnSessionChanged;
        List<Task> stopping;
        lock (gate)
        {
            foreach (var entry in serving.Values)
            {
                entry.Stop.Cancel();
            }

            stopping = [.. serving.Values.Select(entry => entry.Task)];
            serving.Clear();
        }

        SpinWait.SpinUntil(() => stopping.TrueForAll(task => task.IsCompleted), StopWithin);
        if (thisScreen is not null)
        {
            thisScreen.Changed -= Tell;
            thisScreen.Reconnect = null;
            thisScreen.Dispose();
        }
    }

    #endregion

    #region Private Methods

    private static string SettingsKey(Guid spaceId) => $"drover.connector.{spaceId:N}";

    private static string CredentialKey(Guid spaceId) => $"drover.connector.{spaceId:N}.credential";

    private static FolderGuard Guard(IEnumerable<string> folders) =>
        new(folders.Select(path => new ConnectorFolderItem(System.IO.Path.GetFileName(path.TrimEnd(System.IO.Path.DirectorySeparatorChar, System.IO.Path.AltDirectorySeparatorChar)), path)), configFolder: null);

    private static ThisComputerState StateOf(KeptSettings kept, ConnectorCredential credential, string? problem = null) =>
        new(true, credential.ConnectorId, kept.Folders, kept.AllowRoutines, kept.AllowShared, Problem: problem);

    private static string Sentence(Exception exception) => exception switch
    {
        ConnectorRefusedException refused => refused.Message,
        IOException => "That folder could not be read.",
        _ => Failures.Sentence(exception),
    };

    private bool SameServer(Uri origin) =>
        string.Equals(origin.GetLeftPart(UriPartial.Authority), Origin.GetLeftPart(UriPartial.Authority), StringComparison.OrdinalIgnoreCase);

    private async Task<ConnectorCredential> Pair(Guid spaceId)
    {
        var pairing = await api.CreateConnectorPairing(spaceId);
        using var http = connect(Origin);
        var credential = await ConnectorApi.Pair(
            http,
            new SecureTokenStore(storage, CredentialKey(spaceId)),
            pairing.Code,
            Environment.MachineName,
            version,
            CancellationToken.None);

        var spaces = await Spaces();
        if (!spaces.Contains(spaceId))
        {
            await storage.SetAsync(SpacesKey, JsonSerializer.Serialize<List<Guid>>([.. spaces, spaceId], json));
        }

        return credential;
    }

    private async Task Update(Guid spaceId, Func<KeptSettings, KeptSettings> change)
    {
        if (await Read(spaceId) is not { } kept
            || await new SecureTokenStore(storage, CredentialKey(spaceId)).Load(CancellationToken.None) is not { } credential)
        {
            return;
        }

        try
        {
            var changed = change(kept);
            Guard(changed.Folders);
            await Change(spaceId, changed, credential);
        }
        catch (ConnectorRefusedException refused)
        {
            logger.LogWarning(refused, "A folder of this computer could not be offered");
            Show(spaceId, State(spaceId) with { Busy = false, Problem = refused.Message });
        }
    }

    // The connector reads its folders and switches when it starts, so a change starts it again.
    private async Task Change(Guid spaceId, KeptSettings kept, ConnectorCredential credential)
    {
        await storage.SetAsync(SettingsKey(spaceId), JsonSerializer.Serialize(kept, json));
        await StopServing(spaceId);
        Show(spaceId, StateOf(kept, credential));
        Start(spaceId, kept, credential);
    }

    private void Start(Guid spaceId, KeptSettings kept, ConnectorCredential credential)
    {
        var stop = new CancellationTokenSource();
        var task = Task.Run(() => Serve(spaceId, kept, credential, stop.Token), CancellationToken.None);
        lock (gate)
        {
            serving[spaceId] = new Serving(stop, task);
        }
    }

    private async Task Serve(Guid spaceId, KeptSettings kept, ConnectorCredential credential, CancellationToken stopping)
    {
        var store = new SecureTokenStore(storage, CredentialKey(spaceId));

        while (!stopping.IsCancellationRequested)
        {
            try
            {
                var guard = Guard(kept.Folders);
                using var http = connect(credential.Origin);
                using var connector = new ConnectorApi(http, store, TimeProvider.System);
                var settings = new ConnectorSettings(guard.Folders, AgentRegistry.Installed(), version, kept.AllowRoutines, kept.AllowShared);
                using var loop = new ConnectorLoop(connector, settings, guard, store, logger, screen: thisScreen?.Jobs);
                await loop.Run(stopping);
                return;
            }
            catch (ConnectorRemovedException removed)
            {
                logger.LogInformation(removed, "The server no longer knows this computer");
                await Forget(spaceId, GoneSentence);
                return;
            }
            catch (ConnectorRefusedException refused)
            {
                logger.LogWarning(refused, "The connector of this computer cannot start");
                Show(spaceId, StateOf(kept, credential, refused.Message));
                return;
            }
            catch (HttpRequestException unreachable)
            {
                logger.LogWarning(unreachable, "The server could not be reached. Trying again.");
            }

            try
            {
                await Task.Delay(ConnectorLoop.RetryAfter, stopping);
            }
            catch (OperationCanceledException stopped) when (stopping.IsCancellationRequested)
            {
                logger.LogDebug(stopped, "The connector stopped while it waited to try again");
            }
        }
    }

    // The screen was turned on or off: each running connector starts again and reports the screen it is now handed.
    private async Task Reconnect()
    {
        List<Guid> spaces;
        lock (gate)
        {
            spaces = [.. serving.Keys];
        }

        foreach (var spaceId in spaces)
        {
            if (await Read(spaceId) is { } kept
                && await new SecureTokenStore(storage, CredentialKey(spaceId)).Load(CancellationToken.None) is { } credential)
            {
                await StopServing(spaceId);
                Start(spaceId, kept, credential);
            }
        }
    }

    private async Task StopServing(Guid spaceId)
    {
        Serving? current;
        lock (gate)
        {
            serving.Remove(spaceId, out current);
        }

        if (current is not null)
        {
            await current.Stop.CancelAsync();
            await current.Task.ConfigureAwait(ConfigureAwaitOptions.SuppressThrowing);
            current.Stop.Dispose();
        }
    }

    private async Task Forget(Guid spaceId, string? problem = null)
    {
        storage.Remove(SettingsKey(spaceId));
        storage.Remove(CredentialKey(spaceId));
        var spaces = await Spaces();
        await storage.SetAsync(SpacesKey, JsonSerializer.Serialize<List<Guid>>([.. spaces.Where(id => id != spaceId)], json));
        Show(spaceId, ThisComputerState.NotShared with { Problem = problem });
    }

    private async Task<List<Guid>> Spaces() =>
        await storage.GetAsync(SpacesKey) is { Length: > 0 } text ? JsonSerializer.Deserialize<List<Guid>>(text, json) ?? [] : [];

    private async Task<KeptSettings?> Read(Guid spaceId) =>
        await storage.GetAsync(SettingsKey(spaceId)) is { Length: > 0 } text ? JsonSerializer.Deserialize<KeptSettings>(text, json) : null;

    private void Show(Guid spaceId, ThisComputerState state)
    {
        lock (gate)
        {
            states[spaceId] = state;
        }

        Tell();
    }

    private void Tell()
    {
        if (screen is null || SynchronizationContext.Current == screen)
        {
            Changed?.Invoke();
        }
        else
        {
            screen.Post(_ => Changed?.Invoke(), null);
        }
    }

    private void OnSessionChanged() => _ = ResumeAfterSessionChange();

    private async Task ResumeAfterSessionChange()
    {
        try
        {
            await Resume();
        }
        catch (Exception exception) when (exception is JsonException or InvalidOperationException or IOException)
        {
            logger.LogWarning(exception, "The connectors of this computer could not be started");
        }
    }

    #endregion

    #region Nested Types

    /// <summary>What this computer keeps for one space, beside its token: who paired it, its folders and the two switches.</summary>
    private sealed record KeptSettings(Guid UserId, IReadOnlyList<string> Folders, bool AllowRoutines, bool AllowShared);

    private sealed record Serving(CancellationTokenSource Stop, Task Task);

    #endregion
}

