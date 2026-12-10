namespace Drover.Native.Platform;

/// <summary>
/// The system's own settings page for a fix, for one system at one version. A page is listed only for the versions
/// it was read to exist on, so a computer is never sent to a page of another system or of a version it does not run:
/// where nothing is listed the fix opens nothing (docs/architecture/22-your-own-computer.md, "Asked when needed").
/// </summary>
internal static class ScreenFixLinks
{
    #region Constants

    /// <summary>The first macOS the screen is offered on, and the first whose settings pages are listed.</summary>
    public static readonly Version FirstMacOS = new(14, 0);

    private const string MacAccessibility = "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility";

    private const string MacScreenRecording = "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture";

    #endregion

    #region Public Methods

    /// <summary>
    /// The page to open, or null when this system at this version has none for the fix. <paramref name="system"/> is
    /// <c>windows</c>, <c>macos</c> or <c>linux</c>.
    /// </summary>
    public static Uri? For(string system, Version version, ScreenFix fix) => (system, fix) switch
    {
        ("macos", ScreenFix.AccessibilitySettings) when version >= FirstMacOS => new Uri(MacAccessibility),
        ("macos", ScreenFix.ScreenRecordingSettings) when version >= FirstMacOS => new Uri(MacScreenRecording),
        _ => null,
    };

    #endregion
}
