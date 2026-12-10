namespace Drover.Native.Platform;

/// <summary>
/// Where the desktop app gets this computer's screen: what stands between it and bots on this system, and the
/// <see cref="IScreen"/> the connector's screen jobs run against. The driver, the system checks and every line of
/// platform code are behind it (docs/architecture/22-your-own-computer.md, "The driver").
/// </summary>
internal interface IScreenSource
{
    /// <summary>
    /// True when <see cref="Start"/> makes Esc a stop key for as long as a bot holds the screen. The app names Esc to
    /// the person only then.
    /// </summary>
    bool EscStops { get; }

    /// <summary>
    /// What the system says about the screen now, one line for each condition, read each time it is asked. Reading
    /// asks the person nothing: no system prompt is raised by it.
    /// </summary>
    Task<ScreenReport> Check(CancellationToken cancellationToken);

    /// <summary>
    /// The person turned "Let bots use this screen" on: the system is asked for what is still missing, which is the
    /// one time a system prompt may be raised. Where the system has nothing to ask, nothing happens.
    /// </summary>
    Task Request(CancellationToken cancellationToken);

    /// <summary>
    /// Does the one thing the app can do about a failing check on this system: opens the system's own settings page
    /// for this version of it, or turns a system service on. A fix this system has none of does nothing.
    /// </summary>
    Task Fix(ScreenFix fix, CancellationToken cancellationToken);

    /// <summary>
    /// Starts the screen, after <see cref="Check"/> answered <see cref="ScreenReadiness.Ready"/> and the person turned
    /// "Let bots use this screen" on. <paramref name="stop"/> is called when the person presses the stop key. What it
    /// returns is disposed when the person turns the switch off or the app closes. A start that fails for a reason
    /// the person can act on throws <see cref="ScreenStartException"/>, whose sentence the card shows.
    /// </summary>
    Task<IScreen> Start(Action stop, CancellationToken cancellationToken);

    /// <summary>
    /// A bot took the screen, or it let go or was paused. The stop key is registered with the system only while a bot
    /// holds the screen, so at every other time the key is every app's own.
    /// </summary>
    void Hold(bool held);
}


/// <summary>
/// What the system says about offering the screen: one line for each condition this system has, in the order the
/// panel shows them. <see cref="Offered"/> is false where this build has no screen for this system at all, and the
/// card then shows nothing about it.
/// </summary>
internal sealed record ScreenReport(IReadOnlyList<ScreenCheck> Checks, bool Offered = true)
{
    #region Constants

    /// <summary>A system or a processor this build has no screen for.</summary>
    public static readonly ScreenReport NotInThisBuild = new([], Offered: false);

    /// <summary>The findings in the order they decide the readiness: what can never work here first.</summary>
    private static readonly ScreenReadiness[] mostPressing =
    [
        ScreenReadiness.NoDesktopSession,
        ScreenReadiness.ProtectedFolder,
        ScreenReadiness.UnsignedBuild,
        ScreenReadiness.DesktopNotSupported,
        ScreenReadiness.MissingPermission,
        ScreenReadiness.RestartNeeded,
    ];

    #endregion

    #region Properties

    /// <summary>
    /// The lines as one word. A system that can never offer the screen as it is says so before a permission that is
    /// only missing, since the person cannot turn the switch there.
    /// </summary>
    public ScreenReadiness Readiness
    {
        get
        {
            if (!Offered)
            {
                return ScreenReadiness.NotInThisBuild;
            }

            List<ScreenReadiness> found = [.. Checks.Select(check => Of(check.Finding))];
            return mostPressing.Where(found.Contains).DefaultIfEmpty(ScreenReadiness.Ready).First();
        }
    }

    #endregion

    #region Public Methods

    /// <summary>True when both reports say the same lines, so nothing needs to be drawn again.</summary>
    public bool Says(ScreenReport other) => Offered == other.Offered && Checks.SequenceEqual(other.Checks);

    #endregion

    #region Private Methods

    private static ScreenReadiness Of(ScreenFinding finding) => finding switch
    {
        ScreenFinding.NoDesktopSession => ScreenReadiness.NoDesktopSession,
        ScreenFinding.ProtectedFolder => ScreenReadiness.ProtectedFolder,
        ScreenFinding.UnsignedBuild => ScreenReadiness.UnsignedBuild,
        ScreenFinding.NoSession or ScreenFinding.DesktopNotSupported => ScreenReadiness.DesktopNotSupported,
        ScreenFinding.ScreenRecordingNeedsRestart => ScreenReadiness.RestartNeeded,
        ScreenFinding.AccessibilityMissing or ScreenFinding.ScreenRecordingMissing or ScreenFinding.AccessibilityNotRunning
            or ScreenFinding.AccessibilityNotInstalled or ScreenFinding.PortalNotRunning => ScreenReadiness.MissingPermission,
        _ => ScreenReadiness.Ready,
    };

    #endregion
}
