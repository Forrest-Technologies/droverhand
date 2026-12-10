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

    /// <summary>Whether the screen can be offered now, read from the system each time it is asked.</summary>
    Task<ScreenReadiness> Check(CancellationToken cancellationToken);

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
