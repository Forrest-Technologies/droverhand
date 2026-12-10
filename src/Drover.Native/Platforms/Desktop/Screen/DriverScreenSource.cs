namespace Drover.Native.Platform;

/// <summary>
/// This computer's screen through the pinned driver (docs/architecture/22-your-own-computer.md, "The driver").
/// <see cref="Check"/> reads the system and starts nothing. <see cref="Start"/> is the first use: the driver is
/// fetched when it is not here yet, every one of its files is checked against the pin, and only then is it started
/// and asked to speak MCP. Esc is the stop key where the system lets it be registered, and only while a bot holds
/// the screen.
/// </summary>
/// <param name="pin">The version this build runs, and how it is started.</param>
/// <param name="store">Where the driver is kept and checked.</param>
/// <param name="system">What is asked of the system itself, beside the driver.</param>
/// <param name="stopKey">The key that stops a bot, or null on a system that has none yet.</param>
/// <param name="clientVersion">This app's version, as it names itself to the driver.</param>
/// <param name="logger">Where the kind of a failure is written.</param>
/// <param name="facts">Reads what the checks are told from. With none given, this computer's own facts.</param>
/// <param name="inherited">The variables the driver's environment takes from this app's. With none given, the fixed list.</param>
/// <param name="open">Opens a settings page of the system. With none given, no page is opened.</param>
/// <param name="probes">Asks the session what only it can answer. With none given, nothing is asked and those lines pass.</param>
internal sealed class DriverScreenSource(
    DriverPin pin,
    DriverStore store,
    ScreenSystem system,
    IStopKey? stopKey,
    string clientVersion,
    ILogger logger,
    Func<ScreenFacts>? facts = null,
    IReadOnlyList<string>? inherited = null,
    Func<Uri, Task>? open = null,
    ScreenProbes? probes = null) : IScreenSource, IDisposable
{
    #region Constants

    /// <summary>The longest the driver may take to answer the handshake.</summary>
    public static readonly TimeSpan StartLimit = TimeSpan.FromSeconds(30);

    #endregion

    #region Interface Implementations

    public bool EscStops => stopKey?.Works ?? false;

    public async Task<ScreenReport> Check(CancellationToken cancellationToken)
    {
        var here = Facts();

        // The session is asked only where its answer is a line: a session the driver cannot use says so and no more.
        if (probes is not null && here is { System: "linux", HasDriver: true, Linux.Session: LinuxDesktop.X11 })
        {
            here = here with { Accessibility = await probes.Accessibility(cancellationToken) };
        }

        return ScreenPlatform.Report(here);
    }

    public Task Request(CancellationToken cancellationToken) => Task.CompletedTask;

    public async Task Fix(ScreenFix fix, CancellationToken cancellationToken)
    {
        if (fix is ScreenFix.TurnOnAccessibility)
        {
            await (probes?.TurnOnAccessibility(cancellationToken) ?? Task.CompletedTask);
            return;
        }

        var here = Facts();

        if (open is null || ScreenFixLinks.For(here.System, here.Version, fix) is not { } page)
        {
            return;
        }

        try
        {
            await open(page);
        }
        catch (Exception refused) when (refused is InvalidOperationException or NotSupportedException or IOException or ExternalException)
        {
            // The line stays as it is, and its sentence already names the place in the system's settings.
            logger.LogWarning("The system's settings page for {Fix} could not be opened: {Failure}", fix, refused.GetType().Name);
        }
    }

    public async Task<IScreen> Start(Action stop, CancellationToken cancellationToken)
    {
        var program = await store.Ready(cancellationToken);
        var driver = DriverProcess.Start(program, pin.Arguments, pin.Environment, logger, inherited);

        try
        {
            await driver.Initialize(clientVersion, StartLimit, cancellationToken);
        }
        catch
        {
            await driver.DisposeAsync();
            throw;
        }

        stopKey?.Pressed = stop;

        return new CuaDriverScreen(driver, system, () => Hold(false));
    }

    public void Hold(bool held) => stopKey?.Hold(held);

    public void Dispose() => stopKey?.Dispose();

    #endregion

    #region Private Methods

    private ScreenFacts Facts() => facts?.Invoke() ?? ScreenPlatform.Read(store);

    #endregion
}
