#if !__ANDROID__ && !__IOS__
namespace Drover.Native.Checks;

/// <summary>
/// The screen the checks offer to bots in place of this computer's: a few windows of sample apps, where every action
/// is answered as done and nothing is drawn, read or pressed anywhere. A check sets what the system says about the
/// screen. Only the check build of the app has it; the product has no screen until its driver ships.
/// </summary>
internal sealed class SampleScreenSource : IScreenSource
{
    #region Constants

    /// <summary>The sample apps, each with one open window whose id a check names in a job.</summary>
    public static readonly IReadOnlyList<ScreenWindow> Windows =
    [
        new("w-sample-mail", "Sample mail", "Sample inbox", "com.sample.mail"),
        new("w-sample-notes", "Sample notes", "Sample note", "com.sample.notes"),
        new("w-sample-calendar", "Sample calendar", "Sample week", "com.sample.calendar"),
        new("w-sample-sheets", "Sample spreadsheets with a long sample name that runs past the card", "Sample sheet", "com.sample.sheets"),
        new("w-sample-files", "Sample files", "Sample folder", "com.sample.files"),
        new("w-sample-music", "Sample music", "Sample album", "com.sample.music"),
    ];

    /// <summary>The bot a check's jobs name, as the server names the bot the person talks to.</summary>
    public const string Bot = "Sample bot";

    public static readonly string Run = new('a', 32);

    public static readonly string Conversation = new('c', 32);

    public static readonly ScreenCaller Caller = new(Guid.Parse("00000000-0000-7000-8000-0000000000c1"), "Sample computer", "Sample person");

    /// <summary>The lines of a computer where nothing stands in the screen's way.</summary>
    public static readonly ScreenReport Passing = new([new(ScreenCheckKind.WindowsSession, ScreenFinding.Passed), new(ScreenCheckKind.DriverFolder, ScreenFinding.Passed)]);

    #endregion

    #region Properties

    /// <summary>What the system is said to find, as the one check line that stands for it.</summary>
    public ScreenReadiness Readiness
    {
        get => Report.Readiness;
        set => Report = value switch
        {
            ScreenReadiness.NotInThisBuild => ScreenReport.NotInThisBuild,
            ScreenReadiness.NoDesktopSession => new([new(ScreenCheckKind.WindowsSession, ScreenFinding.NoDesktopSession)]),
            ScreenReadiness.ProtectedFolder => new([new(ScreenCheckKind.DriverFolder, ScreenFinding.ProtectedFolder)]),
            ScreenReadiness.UnsignedBuild => new([new(ScreenCheckKind.MacBuild, ScreenFinding.UnsignedBuild)]),
            ScreenReadiness.DesktopNotSupported => new([new(ScreenCheckKind.LinuxSession, ScreenFinding.DesktopNotSupported)]),
            ScreenReadiness.MissingPermission => new([new(ScreenCheckKind.MacAccessibility, ScreenFinding.AccessibilityMissing)]),
            ScreenReadiness.RestartNeeded => new([new(ScreenCheckKind.MacScreenRecording, ScreenFinding.ScreenRecordingNeedsRestart)]),
            _ => Passing,
        };
    }

    /// <summary>Every check line the source answers with.</summary>
    public ScreenReport Report { get; set; } = Passing;

    /// <summary>Each fix a check line's button asked for, in order.</summary>
    public List<ScreenFix> Fixes { get; } = [];

    /// <summary>Whether the stop key would be held now, had the sample screen one.</summary>
    public bool Held { get; private set; }

    #endregion

    #region Interface Implementations

    public bool EscStops => false;

    public Task<ScreenReport> Check(CancellationToken cancellationToken) => Task.FromResult(Report);

    public Task Request(CancellationToken cancellationToken) => Task.CompletedTask;

    public Task Fix(ScreenFix fix, CancellationToken cancellationToken)
    {
        Fixes.Add(fix);
        return Task.CompletedTask;
    }

    public Task<IScreen> Start(Action stop, CancellationToken cancellationToken) => Task.FromResult<IScreen>(new SampleScreen());

    public void Hold(bool held) => Held = held;

    #endregion

    #region Nested Types

    private sealed class SampleScreen : IScreen
    {
        #region Interface Implementations

        public Task<ScreenSize> Size(CancellationToken cancellationToken) => Task.FromResult(new ScreenSize(1920, 1080));

        public Task<bool> Locked(CancellationToken cancellationToken) => Task.FromResult(false);

        public Task<IReadOnlyList<ScreenWindow>> Windows(CancellationToken cancellationToken) => Task.FromResult(SampleScreenSource.Windows);

        public Task<string?> Focused(CancellationToken cancellationToken) => Task.FromResult<string?>(null);

        public Task<ScreenCapture> Capture(string? window, CancellationToken cancellationToken) =>
            throw new NotSupportedException("The sample screen takes no pictures.");

        public Task<ScreenField> Field(string window, string? element, CancellationToken cancellationToken) => Task.FromResult(ScreenField.Open);

        public Task<ScreenAct> Click(string window, ScreenTarget target, ScreenButton button, bool twice, bool foreground, CancellationToken cancellationToken) =>
            Task.FromResult(ScreenAct.Done);

        public Task<ScreenAct> Type(string window, string? element, string text, bool foreground, CancellationToken cancellationToken) =>
            Task.FromResult(ScreenAct.Done);

        public Task<ScreenAct> Key(string window, IReadOnlyList<string> keys, bool foreground, CancellationToken cancellationToken) =>
            Task.FromResult(ScreenAct.Done);

        public Task<ScreenAct> Scroll(string window, ScreenTarget target, ScreenDirection direction, int clicks, bool foreground, CancellationToken cancellationToken) =>
            Task.FromResult(ScreenAct.Done);

        public Task<ScreenWindow> Opener(string? app, Uri? link, CancellationToken cancellationToken) =>
            throw new ConnectorRefusedException("This sample screen opens nothing.");

        public Task<ScreenAct> Open(ScreenWindow app, Uri? link, CancellationToken cancellationToken) =>
            Task.FromResult(ScreenAct.Done);

        public Task Release(CancellationToken cancellationToken) => Task.CompletedTask;

        #endregion
    }

    #endregion
}
#endif
