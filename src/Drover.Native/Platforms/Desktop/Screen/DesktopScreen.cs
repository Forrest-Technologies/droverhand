namespace Drover.Native.Platform;

/// <summary>
/// This computer's screen as the desktop app offers it to bots. It belongs to the computer, across every space the
/// computer is paired in: the two switches (kept in the app's secure storage with the person who set them), the apps
/// the person always allows (kept in a file of the app's own data folder), and the one <see cref="ScreenJobs"/> every
/// space's connector is handed, so one bot holds the screen at a time and Pause stops them all. The screen runs only
/// while that person is signed in, the first switch is on and <see cref="IScreenSource.Check"/> answers ready. A
/// change of that stops the connectors, which then report a screen or none, before the old screen is let go. What
/// stands in the way is told as the lines of the check panel: the system's own lines, then the driver's.
/// </summary>
/// <param name="source">What the screen can do on this system, and the screen itself.</param>
/// <param name="storage">Where the two switches are kept.</param>
/// <param name="appsFile">The file "Apps bots may always use" is kept in.</param>
/// <param name="logger">Where a failure to start is written.</param>
/// <param name="openTestWindow">Opens the small window of the self-test. With none given, the test cannot pass.</param>
/// <param name="restart">Closes the app and opens it again on this card. With none given, a restart does nothing.</param>
/// <param name="time">The clock the self-test waits by.</param>
internal sealed class DesktopScreen(
    IScreenSource source,
    ISecureStorage storage,
    string appsFile,
    ILogger logger,
    Func<Task<IScreenTestWindow>>? openTestWindow = null,
    Func<Task>? restart = null,
    TimeProvider? time = null) : IDisposable
{
    #region Private Fields

    private readonly AllowedApps always = new(appsFile, logger);

    private readonly Lock gate = new();

    /// <summary>One change of the screen at a time: a start, a stop, or a switch.</summary>
    private readonly SemaphoreSlim changing = new(1, 1);

    /// <summary>The requests the person has not answered yet, oldest first.</summary>
    private readonly List<Waiting> asking = [];

    private Guid? person;

    private Kept kept = Kept.Off;

    private ScreenReport report = ScreenReport.NotInThisBuild;

    private ScreenSelfTest selfTest = ScreenSelfTest.NotRun;

    private IScreen? screen;

    private ScreenJobs? jobs;

    private string? problem;

    private bool starting;

    #endregion

    #region Constants

    public const string SettingsKey = "drover.connector.screen";

    public const string StartFailedSentence = "This computer's screen could not be started.";

    private static readonly JsonSerializerOptions json = JsonSerializerOptions.Web;

    #endregion

    #region Properties

    /// <summary>The file of the app's own data folder that "Apps bots may always use" is kept in.</summary>
    public static string AppsFile => System.IO.Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Drover", "Screen", "allowed-apps.json");

    /// <summary>Raised when <see cref="State"/> changed, on whichever thread the change happened on.</summary>
    public event Action? Changed;

    /// <summary>
    /// Starts every running connector again, so each reports the screen it is now handed, or none. Called before the
    /// screen a connector was using is let go.
    /// </summary>
    public Func<Task>? Reconnect { get; set; }

    /// <summary>What each space's connector is handed: the computer's screen jobs, or null while no screen is offered.</summary>
    public ScreenJobs? Jobs
    {
        get
        {
            lock (gate)
            {
                return jobs;
            }
        }
    }

    public ThisScreenState State
    {
        get
        {
            lock (gate)
            {
                var status = jobs?.Status;
                return new ThisScreenState(
                    report.Readiness,
                    kept.Allowed,
                    kept.TakeOver,
                    [.. always.List().Select(app => new AllowedScreenApp(app.Id, ScreenJobs.Shown(app.Name, app.Id)))],
                    status?.Active ?? false,
                    status?.Paused ?? false,
                    status?.Bot,
                    status?.App,
                    [.. asking.Select(waiting => new ScreenAppRequest(waiting.Id, waiting.Question.Bot, waiting.Question.App))],
                    source.EscStops,
                    problem,
                    starting,
                    Freedoms(kept),
                    Checks(),
                    LocalProcess.Platform,
                    selfTest);
            }
        }
    }

    #endregion

    #region Public Methods

    /// <summary>The person signed in: their switches are read, the system is asked, and the screen starts if both say so.</summary>
    public async Task Open(Guid signedIn)
    {
        var read = await storage.GetAsync(SettingsKey) is { Length: > 0 } text ? JsonSerializer.Deserialize<Kept>(text, json) : null;
        var ready = await source.Check(CancellationToken.None);

        lock (gate)
        {
            person = signedIn;
            // What another person signed in here turned on is not theirs to inherit.
            kept = read is not null && read.UserId == signedIn ? read : Kept.Off with { UserId = signedIn };
            report = ready;
        }

        await Apply();
    }

    /// <summary>Nobody is signed in: the screen stops, and what was kept stays for the person who kept it.</summary>
    public async Task Close()
    {
        lock (gate)
        {
            person = null;
            kept = Kept.Off;
        }

        await Apply();
    }

    /// <summary>
    /// Asks the system again, as when the card is opened after the person changed a system setting, and every second
    /// while a line of the check panel has not passed. Nothing is told when every line says what it said before.
    /// </summary>
    public async Task Check()
    {
        var ready = await source.Check(CancellationToken.None);

        lock (gate)
        {
            if (report.Says(ready))
            {
                return;
            }

            report = ready;
        }

        await Apply();
    }

    /// <summary>
    /// The button of a failing line. Trying again fetches, checks and starts the driver once more; a restart closes
    /// the app and opens it on this card; anything else is the system's own, and the system is asked again after it.
    /// </summary>
    public async Task Fix(ScreenFix fix)
    {
        switch (fix)
        {
            case ScreenFix.None:
                return;
            case ScreenFix.TryAgain:
                lock (gate)
                {
                    problem = null;
                }

                await Apply();
                return;
            case ScreenFix.Restart:
                await (restart?.Invoke() ?? Task.CompletedTask);
                return;
            default:
                await source.Fix(fix, CancellationToken.None);
                await Check();
                return;
        }
    }

    /// <summary>
    /// The self-test: the app opens a small window, and the screen finds it, reads it and clicks its button. It runs
    /// only while the screen is offered and no bot holds it, one at a time, and tells how it went.
    /// </summary>
    public async Task Test()
    {
        IScreen? tested;

        lock (gate)
        {
            if (screen is null || selfTest is ScreenSelfTest.Running || jobs?.Status.Active is true)
            {
                return;
            }

            tested = screen;
            selfTest = ScreenSelfTest.Running;
        }

        Changed?.Invoke();
        var passed = false;

        try
        {
            passed = openTestWindow is not null
                && await ScreenTest.Run(tested, openTestWindow, time ?? TimeProvider.System, logger, CancellationToken.None);
        }
        catch (Exception exception) when (exception is not OperationCanceledException)
        {
            // What the driver said could quote the screen; the person is told how it went, the log what kind it was.
            logger.LogWarning("The screen's self-test failed: {Failure}", exception.GetType().Name);
        }

        lock (gate)
        {
            selfTest = passed ? ScreenSelfTest.Passed : ScreenSelfTest.Failed;
        }

        Changed?.Invoke();
    }

    /// <summary>
    /// "Let bots use this screen". Turning it on asks the system first; where the screen can never be offered the
    /// switch stays off. Turning it off ends what a bot was doing, and every connector then reports no screen.
    /// </summary>
    public async Task SetAllowed(bool allowed)
    {
        var ready = await source.Check(CancellationToken.None);
        Kept changed;

        lock (gate)
        {
            if (person is null)
            {
                return;
            }

            report = ready;
            allowed = allowed && ready.Readiness is not (ScreenReadiness.NotInThisBuild or ScreenReadiness.UnsignedBuild
                or ScreenReadiness.DesktopNotSupported or ScreenReadiness.NoDesktopSession or ScreenReadiness.ProtectedFolder);
            problem = null;
            changed = kept = kept with { Allowed = allowed };
        }

        await Keep(changed);

        if (allowed)
        {
            // The one moment the system may ask the person for something: they just asked for the screen.
            await source.Request(CancellationToken.None);
        }

        await Apply();
    }

    /// <summary>"Let bots take over the screen". Takes effect at the bot's next action.</summary>
    public async Task SetTakeOver(bool allowed)
    {
        Kept changed;

        lock (gate)
        {
            if (person is null)
            {
                return;
            }

            changed = kept = kept with { TakeOver = allowed };
            jobs?.TakeOver = allowed;
        }

        await Keep(changed);
        Changed?.Invoke();
    }

    /// <summary>
    /// One of the switches under "Advanced": the person lets bots do something this computer holds back, or holds it
    /// back again. Kept with the other switches for the person who set it, and handed to the screen jobs at once.
    /// Only this method changes it, and only the card calls it.
    /// </summary>
    public async Task SetFreedom(ScreenFreedom freedom, bool allowed)
    {
        Kept changed;

        lock (gate)
        {
            if (person is null)
            {
                return;
            }

            List<ScreenFreedom> freedoms = [.. Freedoms(kept).Where(held => held != freedom)];

            if (allowed)
            {
                freedoms.Add(freedom);
            }

            changed = kept = kept with { Freedoms = [.. freedoms.Order().Select(held => held.ToString())] };
            jobs?.Choices = Choices(changed);
        }

        await Keep(changed);
        Changed?.Invoke();
    }

    public void Pause() => Jobs?.Pause();

    public void Resume() => Jobs?.Resume();

    public void RemoveApp(string id)
    {
        if (always.Remove(id))
        {
            Changed?.Invoke();
        }
    }

    /// <summary>
    /// The person's answer to a request. With none, they closed it: nothing is allowed and the app asks again.
    /// </summary>
    public void Answer(Guid request, ScreenAppChoice? choice)
    {
        if (Take(request) is not { } waiting)
        {
            return;
        }

        switch (choice)
        {
            case ScreenAppChoice.AllowOnce:
                waiting.Answer.TrySetResult(ScreenAppAnswer.AllowOnce);
                break;
            case ScreenAppChoice.AlwaysAllow:
                waiting.Answer.TrySetResult(ScreenAppAnswer.AlwaysAllow);
                break;
            case ScreenAppChoice.DontAllow:
                waiting.Answer.TrySetResult(ScreenAppAnswer.DontAllow);
                break;
            default:
                waiting.Answer.TrySetCanceled();
                break;
        }

        Changed?.Invoke();
    }

    /// <summary>The app closes. Its connectors have stopped by now.</summary>
    public void Dispose()
    {
        ScreenJobs? ending;
        IScreen? ended;

        lock (gate)
        {
            (ending, jobs) = (jobs, null);
            (ended, screen) = (screen, null);
        }

        ending?.Dispose();
        (ended as IDisposable)?.Dispose();
        changing.Dispose();
    }

    #endregion

    #region Starting And Stopping

    /// <summary>Starts or stops the screen so it matches the person, the switch and what the system says.</summary>
    private async Task Apply()
    {
        await changing.WaitAsync();

        try
        {
            bool wanted;
            bool running;

            lock (gate)
            {
                wanted = person is not null && kept.Allowed && report.Readiness is ScreenReadiness.Ready && problem is null;
                running = jobs is not null;
            }

            if (wanted && !running)
            {
                await Start();
            }
            else if (!wanted && running)
            {
                await Stop();
            }
        }
        finally
        {
            changing.Release();
        }

        Changed?.Invoke();
    }

    private async Task Start()
    {
        IScreen started;

        // The first start fetches the driver, which takes a while: the card says so meanwhile.
        lock (gate)
        {
            starting = true;
        }

        Changed?.Invoke();

        try
        {
            started = await source.Start(Pause, CancellationToken.None);
        }
        catch (Exception exception) when (exception is not OperationCanceledException)
        {
            // Whatever the driver said could quote the system; the person is told what to do, the log what kind it was.
            logger.LogWarning("This computer's screen could not be started: {Failure}", exception.GetType().Name);

            lock (gate)
            {
                // A start refused for a reason the person can act on carries this app's own sentence for it.
                problem = exception is ScreenStartException refused ? refused.Message : StartFailedSentence;
            }

            return;
        }
        finally
        {
            lock (gate)
            {
                starting = false;
            }
        }

        var made = new ScreenJobs(started, logger, always: always, ask: Ask);
        made.Changed += Tell;

        lock (gate)
        {
            made.TakeOver = kept.TakeOver;
            made.Choices = Choices(kept);
            screen = started;
            jobs = made;
            problem = null;
        }

        await Reconnected();
    }

    private async Task Stop()
    {
        ScreenJobs? ending;
        IScreen? ended;

        lock (gate)
        {
            (ending, jobs) = (jobs, null);
            (ended, screen) = (screen, null);
            selfTest = ScreenSelfTest.NotRun;
        }

        // No bot holds a screen that is off, so the stop key goes back to whatever app the person is in.
        source.Hold(false);

        // The connectors stop using the screen, and tell the server it is gone, before it is let go.
        await Reconnected();

        if (ending is not null)
        {
            ending.Changed -= Tell;
            ending.Dispose();
        }

        switch (ended)
        {
            case IAsyncDisposable leaving:
                await leaving.DisposeAsync();
                break;
            case IDisposable leaving:
                leaving.Dispose();
                break;
        }
    }

    /// <summary>
    /// The lines of the check panel: what the system says, then the driver, which is fetched, checked and started
    /// only once the person turned the switch on and every line before it passed. Called with the gate held.
    /// </summary>
    private List<ScreenCheck> Checks()
    {
        if (!report.Offered)
        {
            return [];
        }

        var driver = (jobs, starting, problem) switch
        {
            ({ }, _, _) => ScreenFinding.Passed,
            (_, true, _) => ScreenFinding.Checking,
            (_, _, { }) => ScreenFinding.DriverFailed,
            _ => ScreenFinding.NotCheckedYet,
        };

        return [.. report.Checks, new ScreenCheck(ScreenCheckKind.Driver, driver)];
    }

    /// <summary>What the screen jobs are told of the person's choices: a limit holds unless its freedom was turned on.</summary>
    private static ScreenChoices Choices(Kept kept)
    {
        var freedoms = Freedoms(kept);
        return new ScreenChoices(
            AskForEachApp: !freedoms.Contains(ScreenFreedom.EveryApp),
            RefuseApps: !freedoms.Contains(ScreenFreedom.GuardedApps),
            RefuseKeys: !freedoms.Contains(ScreenFreedom.AnyKeys),
            RefuseText: !freedoms.Contains(ScreenFreedom.AnyText));
    }

    private static List<ScreenFreedom> Freedoms(Kept kept) =>
        [.. Enum.GetValues<ScreenFreedom>().Where(freedom => kept.Freedoms?.Contains(freedom.ToString(), StringComparer.Ordinal) ?? false)];

    private Task Reconnected() => Reconnect?.Invoke() ?? Task.CompletedTask;

    private Task Keep(Kept changed) => storage.SetAsync(SettingsKey, JsonSerializer.Serialize(changed, json));

    /// <summary>The screen jobs changed: the stop key is held only while a bot holds the screen and is not paused.</summary>
    private void Tell()
    {
        source.Hold(Jobs?.Status is { Active: true, Paused: false });
        Changed?.Invoke();
    }

    #endregion

    #region The Question For An App

    /// <summary>
    /// What <see cref="ScreenJobs"/> calls at a bot's first action in an app in a conversation. The request waits in
    /// the app until the person answers it, and the bot's action was answered already.
    /// </summary>
    private async Task<ScreenAppAnswer> Ask(ScreenAppQuestion question, CancellationToken cancellationToken)
    {
        var waiting = new Waiting(Guid.CreateVersion7(), question, new(TaskCreationOptions.RunContinuationsAsynchronously));

        lock (gate)
        {
            asking.Add(waiting);
        }

        // The screen was turned off, or the app closes: the question goes with it.
        await using var gone = cancellationToken.Register(() => Answer(waiting.Id, null));
        Changed?.Invoke();
        return await waiting.Answer.Task;
    }

    private Waiting? Take(Guid request)
    {
        lock (gate)
        {
            var index = asking.FindIndex(waiting => waiting.Id == request);

            if (index < 0)
            {
                return null;
            }

            var found = asking[index];
            asking.RemoveAt(index);
            return found;
        }
    }

    #endregion

    #region Nested Types

    /// <summary>
    /// What this computer keeps about its screen: who set the switches, the two switches, and what the person let
    /// bots do under "Advanced", by name. What was kept before "Advanced" existed has none, and a name this build
    /// does not know is read as nothing, so an unknown word never loosens a limit.
    /// </summary>
    private sealed record Kept(Guid UserId, bool Allowed, bool TakeOver, IReadOnlyList<string>? Freedoms = null)
    {
        public static readonly Kept Off = new(Guid.Empty, false, false);
    }

    private sealed record Waiting(Guid Id, ScreenAppQuestion Question, TaskCompletionSource<ScreenAppAnswer> Answer);

    #endregion
}
