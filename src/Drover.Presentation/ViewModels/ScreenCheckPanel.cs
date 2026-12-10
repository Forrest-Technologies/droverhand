namespace Drover.Presentation.ViewModels;

/// <summary>
/// One line of the check panel as it is shown: the sentence, the state in a word, and the one fix when there is one.
/// </summary>
public sealed record ScreenCheckRow(
    ScreenCheckKind Kind,
    ScreenFinding Finding,
    string Sentence,
    string Status,
    ScreenFix Fix,
    string? FixWords)
{
    public bool Passed => Finding is ScreenFinding.Passed;

    /// <summary>True while the check has not been made yet or is being made, which is not a failure.</summary>
    public bool Waiting => Finding is ScreenFinding.NotCheckedYet or ScreenFinding.Checking;
}


/// <summary>
/// The check panel under "Let bots use this screen" in words: one sentence and at most one fix for each condition
/// the head reports, and the same lines as JSON for "Copy details". Both are made from the one list in
/// <see cref="ThisScreenState.Checks"/>, so what a person copies for support is what they saw
/// (docs/architecture/22-your-own-computer.md, "Asked when needed").
/// </summary>
public static class ScreenCheckPanel
{
    #region Constants

    public const string Title = "Checks";

    public const string CopyDetailsWords = "Copy details";

    public const string EveryCheckPassesWords = "Every check passes";

    public const string PassedWords = "Passed";

    public const string NotPassedWords = "Not passed";

    public const string CheckingWords = "Checking";

    public const string NotCheckedYetWords = "Not checked yet";

    public const string TryAgainWords = "Try again";

    public const string RestartWords = "Restart Drover";

    public const string AccessibilitySettingsWords = "Open Accessibility settings";

    public const string ScreenRecordingSettingsWords = "Open Screen Recording settings";

    public const string TurnOnAccessibilityWords = "Turn on accessibility";

    public const string DriverPassedSentence = "The screen driver is the file Drover expects, and it answers.";

    public const string DriverNotCheckedYetSentence = "The screen driver is fetched and checked once the other checks pass.";

    public const string DriverFailedSentence = "This computer's screen could not be started.";

    public const string WindowsSessionPassedSentence = "Drover runs in your own desktop session.";

    public const string DriverFolderPassedSentence = "Windows can start the screen driver from the folder it is kept in.";

    public const string MacBuildPassedSentence = "This is a signed build of Drover, so macOS keeps what you allow it.";

    public const string MacAccessibilityPassedSentence = "macOS lets Drover use other apps' windows.";

    public const string MacAccessibilityMissingSentence =
        "macOS has not allowed Drover to use other apps' windows yet. Turn on Drover under Accessibility.";

    public const string MacScreenRecordingPassedSentence = "macOS lets Drover see this screen.";

    public const string MacScreenRecordingMissingSentence =
        "macOS has not allowed Drover to see this screen yet. Turn on Drover under Screen Recording.";

    public const string MacRestartNeededSentence = "macOS counts Screen Recording only after Drover starts again.";

    public const string LinuxSessionPassedSentence = "The screen driver can use this desktop session.";

    public const string LinuxNoSessionSentence =
        "Drover found no desktop session here, so there is no screen for a bot to use. Open Drover from your own desktop.";

    public const string LinuxAccessibilityPassedSentence = "The accessibility service (AT-SPI) is running.";

    public const string LinuxAccessibilityNotRunningSentence =
        "The accessibility service (AT-SPI) is not running, so a bot could not read or use windows.";

    public const string LinuxAccessibilityNotInstalledSentence =
        "The accessibility service (AT-SPI) is not installed. Install at-spi2-core with your system's packages, then sign in again.";

    public const string LinuxPortalPassedSentence = "The desktop portal is running, which is how this desktop lets the screen driver in.";

    public const string LinuxPortalNotRunningSentence =
        "The desktop portal (xdg-desktop-portal) is not running, so the screen driver cannot ask this desktop for its screen. Install and start it, then sign in again.";

    public const string TestWords = "Test this screen";

    public const string TestRunningSentence = "The screen driver is reading a small window Drover opened and clicking its button.";

    public const string TestPassedSentence = "The test passed: the screen driver read Drover's test window and clicked its button.";

    public const string TestFailedSentence = "The test did not pass: the screen driver could not read Drover's test window and click its button.";

    /// <summary>Every check passed and the driver answers.</summary>
    public const string StatusOk = "ok";

    /// <summary>A check has not passed, so no screen is offered.</summary>
    public const string StatusDegraded = "degraded";

    /// <summary>The driver could not be fetched, was not the pinned file, or did not answer.</summary>
    public const string StatusDriverUnreachable = "driver_unreachable";

    private static readonly JsonWriterOptions indented = new() { Indented = true, Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping };

    #endregion

    #region Public Methods

    /// <summary>The lines of the panel, in the order the head reported them.</summary>
    public static IReadOnlyList<ScreenCheckRow> Rows(ThisScreenState screen) =>
        [.. (screen.Checks ?? []).Select(check => Row(check, screen.Problem))];

    /// <summary>What the panel says while it is closed, so a check that has not passed is never out of sight.</summary>
    public static string Summary(IReadOnlyList<ScreenCheckRow> rows) => rows.Count(row => !row.Passed && !row.Waiting) switch
    {
        0 when rows.Any(row => row.Finding is ScreenFinding.Checking) => CheckingWords,
        0 when rows.Any(row => row.Waiting) => NotCheckedYetWords,
        0 => EveryCheckPassesWords,
        1 => "1 check has not passed",
        var open => $"{open} checks have not passed",
    };

    /// <summary>The whole panel in one word, as a program's exit status would say it.</summary>
    public static string Status(IReadOnlyList<ScreenCheckRow> rows) => rows switch
    {
        _ when rows.Any(row => row.Finding is ScreenFinding.DriverFailed) => StatusDriverUnreachable,
        _ when rows.Count > 0 && rows.All(row => row.Passed) => StatusOk,
        _ => StatusDegraded,
    };

    /// <summary>What the panel says about the self-test, or null before one was run.</summary>
    public static string? SelfTestSentence(ScreenSelfTest test) => test switch
    {
        ScreenSelfTest.Running => TestRunningSentence,
        ScreenSelfTest.Passed => TestPassedSentence,
        ScreenSelfTest.Failed => TestFailedSentence,
        _ => null,
    };

    /// <summary>
    /// The panel as JSON for "Copy details": the status, the system, each line with the sentence the person saw, and
    /// how the self-test went. It holds no path, no name and nothing the driver wrote.
    /// </summary>
    public static string Json(ThisScreenState screen)
    {
        var rows = Rows(screen);
        using var buffer = new MemoryStream();

        using (var writer = new Utf8JsonWriter(buffer, indented))
        {
            writer.WriteStartObject();
            writer.WriteString("status", Status(rows));
            writer.WriteString("system", screen.System ?? "unknown");
            writer.WriteBoolean("allowed", screen.Allowed);
            writer.WriteStartArray("checks");

            foreach (var row in rows)
            {
                writer.WriteStartObject();
                writer.WriteString("check", Snake(row.Kind.ToString()));
                writer.WriteString("result", Snake(row.Finding.ToString()));
                writer.WriteBoolean("passed", row.Passed);
                writer.WriteString("says", row.Sentence);
                writer.WriteEndObject();
            }

            writer.WriteEndArray();
            writer.WriteString("selfTest", Snake(screen.SelfTest.ToString()));
            writer.WriteEndObject();
        }

        return Encoding.UTF8.GetString(buffer.ToArray());
    }

    #endregion

    #region Private Methods

    private static ScreenCheckRow Row(ScreenCheck check, string? problem)
    {
        var fix = Fix(check.Finding);
        return new ScreenCheckRow(check.Kind, check.Finding, Sentence(check, problem), StatusWords(check.Finding), fix, FixWords(fix));
    }

    private static string Sentence(ScreenCheck check, string? problem) => (check.Kind, check.Finding) switch
    {
        (ScreenCheckKind.Driver, ScreenFinding.Passed) => DriverPassedSentence,
        (ScreenCheckKind.WindowsSession, ScreenFinding.Passed) => WindowsSessionPassedSentence,
        (ScreenCheckKind.DriverFolder, ScreenFinding.Passed) => DriverFolderPassedSentence,
        (ScreenCheckKind.MacBuild, ScreenFinding.Passed) => MacBuildPassedSentence,
        (ScreenCheckKind.MacAccessibility, ScreenFinding.Passed) => MacAccessibilityPassedSentence,
        (ScreenCheckKind.MacScreenRecording, ScreenFinding.Passed) => MacScreenRecordingPassedSentence,
        (ScreenCheckKind.LinuxSession, ScreenFinding.Passed) when check.Detail is { Length: > 0 } session =>
            $"This desktop session is {session}, which the screen driver can use.",
        (ScreenCheckKind.LinuxSession, ScreenFinding.Passed) => LinuxSessionPassedSentence,
        (ScreenCheckKind.LinuxAccessibility, ScreenFinding.Passed) => LinuxAccessibilityPassedSentence,
        (ScreenCheckKind.LinuxPortal, ScreenFinding.Passed) => LinuxPortalPassedSentence,
        (_, ScreenFinding.NotCheckedYet) => DriverNotCheckedYetSentence,
        (_, ScreenFinding.Checking) => ComputersViewModel.ScreenStartingWords,
        (_, ScreenFinding.DriverFailed) => problem ?? DriverFailedSentence,
        (_, ScreenFinding.NoDesktopSession) => ComputersViewModel.NoDesktopSessionSentence,
        (_, ScreenFinding.ProtectedFolder) => ComputersViewModel.ProtectedFolderSentence,
        (_, ScreenFinding.UnsignedBuild) => ComputersViewModel.UnsignedBuildSentence,
        (_, ScreenFinding.AccessibilityMissing) => MacAccessibilityMissingSentence,
        (_, ScreenFinding.ScreenRecordingMissing) => MacScreenRecordingMissingSentence,
        (_, ScreenFinding.ScreenRecordingNeedsRestart) => MacRestartNeededSentence,
        (_, ScreenFinding.NoSession) => LinuxNoSessionSentence,
        (_, ScreenFinding.DesktopNotSupported) when check.Detail is { Length: > 0 } session =>
            $"This desktop session is {session}. {ComputersViewModel.DesktopNotSupportedSentence}",
        (_, ScreenFinding.DesktopNotSupported) => ComputersViewModel.DesktopNotSupportedSentence,
        (_, ScreenFinding.AccessibilityNotRunning) => LinuxAccessibilityNotRunningSentence,
        (_, ScreenFinding.AccessibilityNotInstalled) => LinuxAccessibilityNotInstalledSentence,
        (_, ScreenFinding.PortalNotRunning) => LinuxPortalNotRunningSentence,
        _ => DriverFailedSentence,
    };

    private static string StatusWords(ScreenFinding finding) => finding switch
    {
        ScreenFinding.Passed => PassedWords,
        ScreenFinding.Checking => CheckingWords,
        ScreenFinding.NotCheckedYet => NotCheckedYetWords,
        _ => NotPassedWords,
    };

    /// <summary>The one thing the app can do about a finding. A finding only the person can change has none.</summary>
    private static ScreenFix Fix(ScreenFinding finding) => finding switch
    {
        ScreenFinding.DriverFailed => ScreenFix.TryAgain,
        ScreenFinding.AccessibilityMissing => ScreenFix.AccessibilitySettings,
        ScreenFinding.ScreenRecordingMissing => ScreenFix.ScreenRecordingSettings,
        ScreenFinding.ScreenRecordingNeedsRestart => ScreenFix.Restart,
        ScreenFinding.AccessibilityNotRunning => ScreenFix.TurnOnAccessibility,
        _ => ScreenFix.None,
    };

    private static string? FixWords(ScreenFix fix) => fix switch
    {
        ScreenFix.TryAgain => TryAgainWords,
        ScreenFix.Restart => RestartWords,
        ScreenFix.AccessibilitySettings => AccessibilitySettingsWords,
        ScreenFix.ScreenRecordingSettings => ScreenRecordingSettingsWords,
        ScreenFix.TurnOnAccessibility => TurnOnAccessibilityWords,
        _ => null,
    };

    /// <summary><c>MacScreenRecording</c> as <c>mac_screen_recording</c>.</summary>
    private static string Snake(string name)
    {
        var snake = new StringBuilder(name.Length + 4);

        foreach (var letter in name)
        {
            if (char.IsUpper(letter) && snake.Length > 0)
            {
                snake.Append('_');
            }

            snake.Append(char.ToLowerInvariant(letter));
        }

        return snake.ToString();
    }

    #endregion
}
