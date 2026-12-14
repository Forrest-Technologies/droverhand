namespace Drover.Companion;

/// <summary>
/// The one companion of this process: what the accessibility service, the screen and the notifications share. Android
/// makes each of those itself and hands none to another, so they meet here (<see cref="Of"/>). It holds the pairing,
/// the person's switches and the apps they always allow, and it runs the connector for exactly as long as every step
/// of <see cref="PhoneGuide"/> holds: paired, notifications allowed, the service on. Otherwise the phone reports no
/// screen and takes no job.
/// </summary>
// It lives for as long as the process does, and what it owns is disposed when the service that made it ends.
#pragma warning disable CA1001
public sealed class Companion
#pragma warning restore CA1001
{
    #region Private Fields

    private static readonly Lock making = new();

    private static Companion? only;

    private readonly Lock gate = new();

    private readonly Context app;

    private readonly AndroidLog log = new();

    private readonly KeystoreTokenStore tokens;

    private readonly PhoneSettings settings;

    private ScreenService? service;

    private NotificationReader? reader;

    private ScreenJobs? jobs;

    private CancellationTokenSource? running;

    #endregion

    #region Constants

    public const string RemovedSentence = "This phone was removed in DroverHand. Pair it again to let bots use it.";

    public const string UnreachableSentence = "The server could not be reached. Check the address and your connection, then try again.";

    #endregion

    #region Constructors

    private Companion(Context context)
    {
        app = context.ApplicationContext ?? context;
        var files = app.FilesDir!.AbsolutePath;
        tokens = new KeystoreTokenStore(Path.Combine(files, "connector.bin"), log);
        settings = new PhoneSettings(Path.Combine(files, "switches.json"), log);
        Always = new AllowedApps(Path.Combine(files, "allowed-apps.json"), log);
        Folder = new SafFolderTree(app, new PhoneFolderFile(Path.Combine(files, "folder.json"), log));
        Notices = new ScreenNotices(app);
        Switches = settings.Read();
    }

    #endregion

    #region Properties

    /// <summary>The apps the person chose "Always allow" for, kept on this phone only.</summary>
    public AllowedApps Always { get; }

    /// <summary>The one folder the person offered for bots' files, picked in the system's folder picker.</summary>
    public SafFolderTree Folder { get; }

    public ScreenNotices Notices { get; }

    public PhoneSwitches Switches { get; private set; }

    /// <summary>What the server said last that the person should read, such as that this phone was removed there.</summary>
    public string? Problem { get; private set; }

    public bool ServiceOn => service is not null;

    /// <summary>True while the phone reports its screen and takes jobs.</summary>
    public bool Offered
    {
        get
        {
            lock (gate)
            {
                return running is not null;
            }
        }
    }

    public ScreenStatus Status => jobs?.Status ?? new ScreenStatus(false, false, null);

    public string Version => Packages.Version(app, log);

    /// <summary>Raised when anything the companion's screen shows has changed. It may come on any thread.</summary>
    public event Action? Changed;

    #endregion

    #region Public Methods

    public static Companion Of(Context context)
    {
        lock (making)
        {
            return only ??= new Companion(context);
        }
    }

    /// <summary>What holds on this phone now, read again each time.</summary>
    public async Task<PhoneReadiness> Readiness()
    {
        var paired = await tokens.Load(CancellationToken.None) is not null;
        return new PhoneReadiness(paired, Notices.Allowed, ServiceOn, Build.VERSION.SdkInt >= BuildVersionCodes.Tiramisu);
    }

    /// <summary>The server and names this phone is paired under, or null.</summary>
    public Task<ConnectorCredential?> Paired() => tokens.Load(CancellationToken.None);

    /// <summary>
    /// Asks the server to pair this phone and holds what it answers in memory. Nothing is kept and nothing runs until
    /// <see cref="Keep"/>; <see cref="Decline"/> removes the phone from the server again.
    /// </summary>
    public async Task<PendingPairing> Pair(Uri origin, string code)
    {
        var held = new PendingTokenStore();
        using var http = ConnectorHttp.Create(origin);
        var credential = await ConnectorApi.Pair(http, held, code, Build.Model ?? "Android phone", Version, CancellationToken.None);
        return new PendingPairing(credential, held);
    }

    /// <summary>The person's "Pair".</summary>
    public async Task Keep(PendingPairing pairing)
    {
        CellularSession.Reset(app);
        await tokens.Save(pairing.Credential, CancellationToken.None);
        Problem = null;
        await Refresh();
    }

    /// <summary>The person's "Don't pair": the server forgets this phone, and nothing was kept here.</summary>
    public async Task Decline(PendingPairing pairing)
    {
        using var http = ConnectorHttp.Create(pairing.Credential.Origin);
        using var api = new ConnectorApi(http, pairing.Held, TimeProvider.System);

        try
        {
            await api.RemoveSelf(CancellationToken.None);
        }
        catch (Exception exception) when (exception is HttpRequestException or ConnectorRemovedException)
        {
            // The server keeps the row until the person removes it there; this phone holds nothing of it either way.
            log.LogWarning(exception, "The server could not be told that this phone was not paired.");
        }
    }

    /// <summary>"Remove this phone": stops, tells the server, and forgets the pairing.</summary>
    public async Task Unpair()
    {
        CellularSession.Reset(app);
        Stop();

        if (await tokens.Load(CancellationToken.None) is { } credential)
        {
            using var http = ConnectorHttp.Create(credential.Origin);
            using var api = new ConnectorApi(http, tokens, TimeProvider.System);

            try
            {
                await api.RemoveSelf(CancellationToken.None);
            }
            catch (Exception exception) when (exception is HttpRequestException or ConnectorRemovedException)
            {
                log.LogWarning(exception, "The server could not be told that this phone stopped.");
                await tokens.Delete(CancellationToken.None);
            }
        }

        Problem = null;
        await Refresh();
    }

    /// <summary>The person turned a switch. It is kept on the phone and holds from the next job on.</summary>
    public void Set(PhoneSwitches switches)
    {
        Switches = switches;
        settings.Write(switches);
        Apply();
        Changed?.Invoke();
    }

    /// <summary>
    /// The person picked a folder. It replaces the one offered, and the connector starts again so the server is told
    /// of it. False when Android would not keep the permission, and then no folder is offered.
    /// </summary>
    public async Task<bool> OfferFolder(Android.Net.Uri tree)
    {
        var offered = Folder.Choose(tree) is not null;
        await Restart();
        return offered;
    }

    /// <summary>"Stop offering this folder": Android's permission is given back and the server is told.</summary>
    public async Task StopOfferingFolder()
    {
        Folder.Forget();
        await Restart();
    }

    /// <summary>Stop in the notification, or Pause here.</summary>
    public void Pause() => jobs?.Pause();

    /// <summary>Only the person resumes: Resume in the notification, or here.</summary>
    public void Resume() => jobs?.Resume();

    internal void TouchBegan(PhoneTouch touch) =>
        touch.PauseIfNeeded(jobs, Switches.PauseOnTouch, () => service?.ForegroundApp());

    private Task Restart()
    {
        Stop();
        return Refresh();
    }

    /// <summary>Starts or stops offering the screen, by what holds now. Called whenever a step may have changed.</summary>
    public async Task Refresh()
    {
        var offers = PhoneGuide.Offers(await Readiness()) && jobs is not null;

        if (offers)
        {
            Start();
        }
        else
        {
            Stop();
        }

        Show();
        Changed?.Invoke();
    }

    #endregion

    #region The Service

    internal void ServiceStarted(ScreenService started)
    {
        service = started;
        var screen = new PhoneScreen(started, log, () => reader);
        jobs = new ScreenJobs(screen, log, TimeProvider.System, Always, Notices.Ask, ScreenLimits.For(LocalProcess.Platform));
        jobs.Changed += OnScreenChanged;
        Apply();
        _ = Refresh();
    }

    internal void ServiceStopped()
    {
        var offered = Offered;
        Stop();

        if (jobs is { } ended)
        {
            ended.Changed -= OnScreenChanged;
            ended.Dispose();
        }

        jobs = null;
        service = null;
        Notices.Clear();

        if (offered)
        {
            _ = TellTheServerThereIsNoScreen();
        }

        Changed?.Invoke();
    }

    /// <summary>The person allowed notification access: bots may read the notifications showing, once their screen is on.</summary>
    internal void ReaderStarted(NotificationReader started) => reader = started;

    internal void ReaderStopped(NotificationReader stopped)
    {
        if (ReferenceEquals(reader, stopped))
        {
            reader = null;
        }
    }

    private void Apply()
    {
        if (jobs is { } current)
        {
            current.Choices = Switches.Choices;
        }
    }

    private void OnScreenChanged()
    {
        Show();
        Changed?.Invoke();
    }

    /// <summary>The ongoing notification, for as long as the screen is offered. A person who swiped it away gets it back.</summary>
    internal void Show()
    {
        if (Offered)
        {
            Notices.ShowStatus(Status);
        }
        else
        {
            Notices.HideStatus();
        }
    }

    #endregion

    #region The Connector

    private void Start()
    {
        CancellationTokenSource started;

        lock (gate)
        {
            if (running is not null || jobs is null)
            {
                return;
            }

            started = running = new CancellationTokenSource();
        }

        _ = Task.Run(() => Run(jobs, started.Token));
    }

    private void Stop()
    {
        CellularSession.Stop();
        CancellationTokenSource? stopped;

        lock (gate)
        {
            stopped = running;
            running = null;
        }

        stopped?.Cancel();
        stopped?.Dispose();
    }

    /// <summary>
    /// One connector for this phone: at most one folder, through <see cref="SafFolderTree"/>, no agents and no shell,
    /// and a screen. A server that cannot be reached is tried again;
    /// a server that no longer knows this phone ends it, and the companion says so.
    /// </summary>
    private async Task Run(ScreenJobs screen, CancellationToken stopping)
    {
        while (!stopping.IsCancellationRequested)
        {
            try
            {
                if (await tokens.Load(stopping) is not { } credential)
                {
                    return;
                }

                using var http = ConnectorHttp.Create(credential.Origin);
                using var api = new ConnectorApi(http, tokens, TimeProvider.System);
                using var loop = new ConnectorLoop(api, new ConnectorSettings([], [], Version), new FolderGuard([], null), tokens, log, screen: screen, tree: Folder);
                using var connected = CancellationTokenSource.CreateLinkedTokenSource(stopping);
                var screenRun = loop.Run(connected.Token);
                var cellularRun = CellularSession.Poll(app, api, tokens, log, connected.Token);
                var completed = await Task.WhenAny(screenRun, cellularRun);
                try
                {
                    await completed;
                }
                finally
                {
                    await connected.CancelAsync();
                    try
                    {
                        await Task.WhenAll(screenRun, cellularRun);
                    }
                    catch (OperationCanceledException cancelled) when (connected.IsCancellationRequested)
                    {
                        log.LogDebug(cancelled, "The other connector half stopped.");
                    }
                }
                return;
            }
            catch (ConnectorRemovedException removed)
            {
                log.LogInformation(removed, "The server no longer knows this phone.");
                Ended(RemovedSentence);
                return;
            }
            catch (ConnectorRefusedException refused)
            {
                // The sentence is the server's own, written for the person to read.
                log.LogWarning(refused, "The connector of this phone cannot start.");
                Ended(refused.Message);
                return;
            }
            catch (HttpRequestException unreachable)
            {
                log.LogWarning(unreachable, "The server could not be reached. Trying again.");
            }
            catch (OperationCanceledException stopped) when (stopping.IsCancellationRequested)
            {
                log.LogInformation(stopped, "The connector stopped.");
                return;
            }

            try
            {
                await Task.Delay(ConnectorLoop.RetryAfter, stopping);
            }
            catch (OperationCanceledException stopped) when (stopping.IsCancellationRequested)
            {
                log.LogInformation(stopped, "The connector stopped while it waited to try again.");
            }
        }
    }

    private void Ended(string problem)
    {
        CellularSession.Pause(app);
        Problem = problem;
        Stop();
        Show();
        Changed?.Invoke();
    }

    /// <summary>
    /// The service was turned off: one state with no screen, so the server stops offering this phone and deletes its
    /// screen approvals. If it cannot be sent, the server still sees that no connector is claiming jobs.
    /// </summary>
    private async Task TellTheServerThereIsNoScreen()
    {
        try
        {
            if (await tokens.Load(CancellationToken.None) is not { } credential)
            {
                return;
            }

            using var limit = new CancellationTokenSource(TimeSpan.FromSeconds(20));
            using var http = ConnectorHttp.Create(credential.Origin);
            using var api = new ConnectorApi(http, tokens, TimeProvider.System);
            await api.SendState(new ConnectorStateRequest([], [], Version, false, false), limit.Token);
        }
        catch (Exception exception) when (exception is HttpRequestException or OperationCanceledException or ConnectorRemovedException or ConnectorRefusedException)
        {
            log.LogWarning(exception, "The server could not be told that this phone's screen is off.");
        }
    }

    #endregion
}


/// <summary>A pairing the server answered that the person has not said "Pair" to yet. Prints nothing of its token.</summary>
public sealed record PendingPairing(ConnectorCredential Credential, PendingTokenStore Held)
{
    public override string ToString() => nameof(PendingPairing);
}
