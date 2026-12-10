namespace Drover.Presentation.Platform;

/// <summary>
/// What this desktop lets the bots of one space do. <see cref="ConnectorId"/> names the row the server lists for it.
/// The folders and the two switches are kept on this computer only; no server route can change them.
/// </summary>
public sealed record ThisComputerState(
    bool Shared,
    Guid? ConnectorId,
    IReadOnlyList<string> Folders,
    bool AllowRoutines,
    bool AllowShared,
    bool Busy = false,
    string? Problem = null)
{
    public static readonly ThisComputerState NotShared = new(false, null, [], false, false);
}


/// <summary>
/// Whether this computer's screen can be offered to bots now, as the desktop head reads it from the system.
/// </summary>
public enum ScreenReadiness
{
    /// <summary>This build of the app has nothing that can show or use the screen, so nothing about it is offered.</summary>
    NotInThisBuild,

    Ready,

    /// <summary>macOS has not granted Accessibility or Screen Recording yet.</summary>
    MissingPermission,

    /// <summary>macOS granted Screen Recording, which counts only after the app starts again.</summary>
    RestartNeeded,

    /// <summary>An unsigned build, which macOS will not keep the screen's permissions for.</summary>
    UnsignedBuild,

    /// <summary>A Wayland desktop that does not let one app use another's windows.</summary>
    DesktopNotSupported,

    /// <summary>The app runs where Windows shows no desktop to a person, as a service does.</summary>
    NoDesktopSession,

    /// <summary>The screen driver is kept in a folder Windows starts programs from for its own packages only.</summary>
    ProtectedFolder,
}


/// <summary>One condition this computer's screen needs, as a line of the check panel under the switch.</summary>
public enum ScreenCheckKind
{
    /// <summary>The screen driver: the pinned file, checked, started and answering.</summary>
    Driver,

    /// <summary>Windows: the app runs in a session that has a desktop.</summary>
    WindowsSession,

    /// <summary>Windows: the driver is kept where Windows lets a program be started from.</summary>
    DriverFolder,

    /// <summary>macOS: this is a signed build, which the system keeps permissions for.</summary>
    MacBuild,

    MacAccessibility,

    MacScreenRecording,

    /// <summary>Linux: X11 or Wayland, and which desktop.</summary>
    LinuxSession,

    /// <summary>Linux: the accessibility service the driver reads windows through.</summary>
    LinuxAccessibility,

    /// <summary>Linux on Wayland: the desktop's portal, which is how the desktop lets the driver in.</summary>
    LinuxPortal,
}


/// <summary>What one check found. Each finding has one sentence, and at most one fix.</summary>
public enum ScreenFinding
{
    Passed,

    /// <summary>The driver is fetched and checked only once the person turns the switch on.</summary>
    NotCheckedYet,

    /// <summary>The driver is being fetched, checked or started now.</summary>
    Checking,

    /// <summary>The driver could not be fetched, was not the pinned file, or did not start. The state's problem says which.</summary>
    DriverFailed,

    NoDesktopSession,

    ProtectedFolder,

    UnsignedBuild,

    AccessibilityMissing,

    ScreenRecordingMissing,

    /// <summary>macOS allowed Screen Recording, which counts only after the app starts again.</summary>
    ScreenRecordingNeedsRestart,

    /// <summary>Linux: neither an X11 nor a Wayland session was found.</summary>
    NoSession,

    /// <summary>A Wayland desktop the driver cannot work on.</summary>
    DesktopNotSupported,

    AccessibilityNotRunning,

    AccessibilityNotInstalled,

    PortalNotRunning,
}


/// <summary>
/// One line of the check panel. <see cref="Detail"/> is a few plain words the head read from the system and made
/// safe to show, such as "X11" for the session.
/// </summary>
public sealed record ScreenCheck(ScreenCheckKind Kind, ScreenFinding Finding, string? Detail = null)
{
    public bool Passed => Finding is ScreenFinding.Passed;
}


/// <summary>The one thing the app can do about a failing check when the person presses its button.</summary>
public enum ScreenFix
{
    None,

    /// <summary>Fetch, check and start the driver again.</summary>
    TryAgain,

    /// <summary>Close the app and open it again on this card.</summary>
    Restart,

    /// <summary>Open the system's own Accessibility settings.</summary>
    AccessibilitySettings,

    /// <summary>Open the system's own Screen Recording settings.</summary>
    ScreenRecordingSettings,

    /// <summary>Linux: start the accessibility service and turn it on for the desktop.</summary>
    TurnOnAccessibility,
}


/// <summary>The self-test at the end of the check panel: the driver reads and clicks a button in a window the app opens.</summary>
public enum ScreenSelfTest
{
    NotRun,
    Running,
    Passed,
    Failed,
}


/// <summary>An app the person chose "Always allow" for: what the system calls it, and its name as they saw it.</summary>
public sealed record AllowedScreenApp(string Id, string Name);


/// <summary>
/// Something a person can let bots do on their own screen that this computer holds back until they say so. Each one
/// is off until the person turns it on in the desktop app on that computer, and nothing else turns it on.
/// </summary>
public enum ScreenFreedom
{
    /// <summary>A bot uses any app without the person being asked about each one first.</summary>
    EveryApp,

    /// <summary>A bot is let into apps that keep passwords or money, terminals and the system's settings.</summary>
    GuardedApps,

    /// <summary>A bot presses any key combination, the ones that lock, sign out or delete for good included.</summary>
    AnyKeys,

    /// <summary>A bot types any text, a command that destroys data or runs a download included.</summary>
    AnyText,
}


/// <summary>A bot's first action in an app in a conversation, waiting for the person's answer on this computer.</summary>
public sealed record ScreenAppRequest(Guid Id, string Bot, string App);


/// <summary>The person's answer to a <see cref="ScreenAppRequest"/>.</summary>
public enum ScreenAppChoice
{
    DontAllow,
    AllowOnce,
    AlwaysAllow,
}


/// <summary>
/// This computer's screen as the app shows it. The two switches, the apps and Pause belong to the computer, across
/// every space it is paired in, and are kept on it only. <see cref="Bot"/> and <see cref="App"/> are text the
/// connector already made safe to show. <see cref="EscStops"/> is true only when the head registered Esc as a stop
/// key, so the app never promises a key that does nothing. <see cref="Starting"/> is true while the screen is being
/// made ready, which the first time fetches its driver. <see cref="Freedoms"/> holds what the person let bots do
/// beyond the limits every computer starts with; with none, every limit holds. <see cref="Checks"/> are the lines of
/// the check panel in the order they are shown, <see cref="System"/> is <c>windows</c>, <c>macos</c> or <c>linux</c>,
/// and <see cref="SelfTest"/> is how the last self-test went.
/// </summary>
public sealed record ThisScreenState(
    ScreenReadiness Readiness,
    bool Allowed,
    bool TakeOver,
    IReadOnlyList<AllowedScreenApp> Apps,
    bool InUse = false,
    bool Paused = false,
    string? Bot = null,
    string? App = null,
    IReadOnlyList<ScreenAppRequest>? Asking = null,
    bool EscStops = false,
    string? Problem = null,
    bool Starting = false,
    IReadOnlyList<ScreenFreedom>? Freedoms = null,
    IReadOnlyList<ScreenCheck>? Checks = null,
    string? System = null,
    ScreenSelfTest SelfTest = ScreenSelfTest.NotRun)
{
    public static readonly ThisScreenState None = new(ScreenReadiness.NotInThisBuild, false, false, []);
}


/// <summary>
/// The desktop app as one of the person's computers. Pressing the button picks a folder and, the first time, pairs this
/// computer with the person's own session, with no code shown. The connector runs while the app is open and the person
/// who paired it is signed in, and stops when the app closes.
/// </summary>
public interface IThisComputer
{
    event Action? Changed;

    ThisComputerState State(Guid spaceId);

    /// <summary>Asks for a folder and offers it to the space's bots, pairing this computer first when it is not yet.</summary>
    Task AddFolder(Guid spaceId);

    Task RemoveFolder(Guid spaceId, string folder);

    Task SetAllowRoutines(Guid spaceId, bool allowed);

    Task SetAllowShared(Guid spaceId, bool allowed);

    /// <summary>Stops the connector, removes this computer from the space and forgets everything kept for it.</summary>
    Task StopSharing(Guid spaceId);

    /// <summary>This computer's screen: what it can do, the person's two switches, and what a bot is doing on it.</summary>
    ThisScreenState Screen { get; }

    /// <summary>Reads again what the screen can do on this computer, as when its card is opened.</summary>
    Task CheckScreen();

    /// <summary>Does the one thing the app can do about a failing check: open a settings page, try again, restart.</summary>
    Task FixScreen(ScreenFix fix);

    /// <summary>
    /// Runs the self-test: the app opens a small window, and the driver reads it and clicks its button. How it went
    /// is in <see cref="ThisScreenState.SelfTest"/>.
    /// </summary>
    Task TestScreen();

    /// <summary>
    /// "Let bots use this screen". Off stops offering the screen in every space and ends what a bot was doing on it.
    /// </summary>
    Task SetAllowScreen(bool allowed);

    /// <summary>"Let bots take over the screen": a bot may act in the foreground where it cannot in the background.</summary>
    Task SetTakeOver(bool allowed);

    /// <summary>
    /// Lets bots do one thing this computer holds back, or holds it back again. Kept on this computer for the person
    /// who set it; the server is never told and can never change it.
    /// </summary>
    Task SetScreenFreedom(ScreenFreedom freedom, bool allowed);

    /// <summary>The person stops the bot. Every screen job is answered at once until <see cref="ResumeScreen"/>.</summary>
    void PauseScreen();

    void ResumeScreen();

    /// <summary>Takes an app off "Apps bots may always use", so it asks again at its next use.</summary>
    void RemoveAllowedApp(string id);

    /// <summary>The person's answer to a request, or none when they closed it: nothing is allowed and the app asks again.</summary>
    void AnswerApp(Guid request, ScreenAppChoice? choice);
}
