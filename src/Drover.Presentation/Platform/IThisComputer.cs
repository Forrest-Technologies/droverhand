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
/// beyond the limits every computer starts with; with none, every limit holds.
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
    IReadOnlyList<ScreenFreedom>? Freedoms = null)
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
